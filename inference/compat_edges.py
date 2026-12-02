"""Compatibility edges, via the openai SDK (max_retries=0):

1. Documented refusals -> expect HTTP 400, type invalid_request_error, code unsupported_parameter:
   previous_response_id; temperature on an Anthropic model; built-in web_search tool;
   stop on an OpenAI model (Chat Completions).
2. One full function-tool round trip on /v1/responses.
3. context_length_exceeded on anthropic/claude-haiku-5.5 (64,000 prompt tokens on the
   Moss key): prompts ramped ~50k -> 60k -> 63k -> 66k tokens, stopping at the first error.
"""

import json

from .common import Run, base_args, main_wrapper, openai_client, sdk_call

FAST = "moss/fastlane-1"
HAIKU = "anthropic/claude-haiku-5.5"
OPENAI_MODEL = "openai/gpt-6-luna"


def main():
    args = base_args(__doc__).parse_args()
    run = Run("compat_edges", args.budget)
    c = openai_client()
    verdicts = []

    def refusal(name, field, endpoint, model, params, fn):
        rec = sdk_call(run, endpoint=endpoint, model=model, params=params, fn=fn, extra={"case": name})
        e = (rec["error"] or {}).get("error", {}) if isinstance(rec["error"], dict) else {}
        clean = (rec["status"] == 400 and e.get("type") == "invalid_request_error"
                 and e.get("code") == "unsupported_parameter")
        names_field = field in (e.get("message") or "")
        v = "PASS" if clean and names_field else ("PARTIAL" if clean else "FAIL")
        verdicts.append((name, v))
        print(f"[{v:7}] {name:38} status={rec['status']} type={e.get('type')} code={e.get('code')} "
              f"names_field={names_field} request_id={rec['x_moss_request_id']}\n          message: {e.get('message')}")
        if rec["status"] == 200:
            print(f"          (not refused) output: {rec['output_text']!r}")
        run.write({"kind": "verdict", "case": name, "verdict": v, "clean_400": clean, "message_names_field": names_field})

    def tool_round_trip():
        tools = [{"type": "function", "name": "lookup_order", "description": "Look up an order by its id.",
                  "parameters": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}}]
        user = {"role": "user", "content": "Where is my order A1-7731? Use the tool."}
        p1 = {"model": FAST, "input": [user], "tools": tools, "max_output_tokens": 200}
        r1 = sdk_call(run, endpoint="/responses", model=FAST, params=p1, extra={"case": "tool_round_trip", "step": 1},
                      fn=lambda: c.responses.with_raw_response.create(**p1))
        resp = r1["_parsed"]
        if resp is None:
            print(f"[FAIL   ] tool round trip step 1: status={r1['status']} error={r1['error']}")
            verdicts.append(("tool_round_trip", "FAIL"))
            return
        calls = [o for o in resp.output if o.type == "function_call"]
        print(f"step 1: {len(calls)} function_call(s): " + ", ".join(f"{fc.name}({fc.arguments})" for fc in calls))
        if not calls:
            verdicts.append(("tool_round_trip", "FAIL (no function_call)"))
            print(f"[FAIL   ] model answered without calling the tool: {resp.output_text!r}")
            return
        result = "Order A1-7731 shipped on Nov 28 and is waiting at pickup locker DOCK-14."
        items = [user] + [fc.model_dump(exclude_none=True) for fc in calls]
        items += [{"type": "function_call_output", "call_id": fc.call_id, "output": result} for fc in calls]
        p2 = {"model": FAST, "input": items, "tools": tools, "max_output_tokens": 200}
        r2 = sdk_call(run, endpoint="/responses", model=FAST, params=p2, extra={"case": "tool_round_trip", "step": 2},
                      fn=lambda: c.responses.with_raw_response.create(**p2))
        text = r2["output_text"] or ""
        args_ok = all(json.loads(fc.arguments or "{}").get("id") == "A1-7731" for fc in calls)
        ok = r2["status"] == 200 and "DOCK-14" in text.upper()
        v = "PASS" if ok and args_ok else "FAIL"
        verdicts.append(("tool_round_trip", v))
        print(f"[{v:7}] tool round trip: args_ok={args_ok} final={text!r}")
        run.write({"kind": "verdict", "case": "tool_round_trip", "verdict": v, "args_ok": args_ok})

    def context_ramp():
        sentence = "The quick brown fox jumps over the lazy dog near the quiet river bank. "
        tokens_per_sentence = 15.0  # initial guess, recalibrated from usage.input_tokens
        for target in (50_000, 60_000, 63_000, 66_000):
            n = int(target / tokens_per_sentence)
            prompt = "Ignore the filler text below and reply only with OK.\n\n" + sentence * n
            p = {"model": HAIKU, "input": prompt, "max_output_tokens": 16}
            rec = sdk_call(run, endpoint="/responses", model=HAIKU, params={k: v for k, v in p.items() if k != "input"},
                           est_input_tokens=int(n * tokens_per_sentence) + 50,
                           extra={"case": "context_ramp", "target_tokens": target, "sentences": n,
                                  "prompt_chars": len(prompt)},
                           fn=lambda: c.responses.with_raw_response.create(**p))
            u = rec["usage"] or {}
            e = (rec["error"] or {}).get("error", {}) if isinstance(rec["error"], dict) else {}
            print(f"  target~{target:>6} sentences={n:>5} -> status={rec['status']} input_tokens={u.get('input_tokens')} "
                  f"code={e.get('code')} msg={e.get('message')}")
            if rec["status"] != 200:
                v = "PASS" if (rec["status"] == 400 and e.get("code") == "context_length_exceeded") else "FAIL"
                verdicts.append((f"context_length_exceeded (@~{target} tok)", v))
                run.write({"kind": "verdict", "case": "context_ramp", "verdict": v, "first_error_target": target,
                           "error": rec["error"]})
                return
            if u.get("input_tokens"):
                tokens_per_sentence = (u["input_tokens"] - 15) / n  # recalibrate
        verdicts.append(("context_length_exceeded", "FAIL (no error up to ~66k)"))
        run.write({"kind": "verdict", "case": "context_ramp", "verdict": "no_error_up_to_66k"})

    def body():
        msg = [{"role": "user", "content": "Say hi."}]
        print("== documented refusals")
        p = {"model": FAST, "input": "Say hi.", "previous_response_id": "resp_does_not_exist", "max_output_tokens": 16}
        refusal("previous_response_id (responses)", "previous_response_id", "/responses", FAST, p,
                lambda: c.responses.with_raw_response.create(**p))
        p2 = {"model": HAIKU, "input": "Say hi.", "temperature": 0.2, "max_output_tokens": 16}
        refusal("temperature on claude-haiku-5.5", "temperature", "/responses", HAIKU, p2,
                lambda: c.responses.with_raw_response.create(**p2))
        p3 = {"model": FAST, "input": "Say hi.", "tools": [{"type": "web_search"}], "max_output_tokens": 16}
        refusal("built-in web_search tool", "web_search", "/responses", FAST, p3,
                lambda: c.responses.with_raw_response.create(**p3))
        p4 = {"model": OPENAI_MODEL, "messages": msg, "stop": ["\n"], "max_tokens": 16}
        refusal(f"stop on {OPENAI_MODEL} (chat)", "stop", "/chat/completions", OPENAI_MODEL, p4,
                lambda: c.chat.completions.with_raw_response.create(**p4))
        print("\n== tool-calling round trip")
        tool_round_trip()
        print("\n== context_length_exceeded ramp on claude-haiku-5.5")
        context_ramp()
        print("\n== verdicts")
        for name, v in verdicts:
            print(f"  {v:28} {name}")

    main_wrapper(run, body)


if __name__ == "__main__":
    main()
