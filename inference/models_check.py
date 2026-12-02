"""GET /v1/models and diff it against the models.md price table."""

from .common import Run, base_args, main_wrapper, openai_client, sdk_call
from .pricing import ALIASES, PRICES


def main():
    args = base_args(__doc__).parse_args()
    run = Run("models_check", args.budget)

    def body():
        client = openai_client()
        rec = sdk_call(run, endpoint="/models", model=None, params={},
                       fn=lambda: client.with_raw_response.models.list())
        page = rec["_parsed"]
        if page is None:
            print(f"GET /v1/models failed: status={rec['status']} error={rec['error']}")
            return
        items = [m.model_dump() for m in page.data]
        served = {m["id"] for m in items}
        documented = set(PRICES)

        print(f"GET /v1/models -> HTTP {rec['status']}  request_id={rec['x_moss_request_id']}  {rec['total_ms']:.0f} ms")
        print(f"ratelimit headers: {rec['ratelimit'] or 'none'}\n")
        print(f"{'model id':40} {'served':7} {'in models.md':12} owned_by")
        for mid in sorted(served | documented):
            owned = next((m.get('owned_by') for m in items if m['id'] == mid), '')
            print(f"{mid:40} {'yes' if mid in served else 'NO':7} {'yes' if mid in documented else 'NO':12} {owned}")

        only_served = sorted(served - documented - set(ALIASES))
        only_doc = sorted(documented - served)
        aliases = sorted(served & set(ALIASES))
        print(f"\nserved: {len(served)}  documented: {len(documented)}  matching: {len(served & documented)}")
        print(f"served but NOT in models.md table: {only_served or 'none'}")
        print(f"in models.md table but NOT served: {only_doc or 'none'}")
        if aliases:
            print(f"documented aliases also listed: {aliases}")
        shape_issues = [m for m in items if m.get("object") != "model" or m.get("owned_by") != "moss" or m.get("created") != 0]
        print(f"entries deviating from documented shape (object=model, created=0, owned_by=moss): {len(shape_issues)}")
        for m in shape_issues:
            print(f"   {m}")
        run.write({"kind": "diff", "served": sorted(served), "only_served": only_served,
                   "only_documented": only_doc, "shape_issues": shape_issues})

    main_wrapper(run, body)


if __name__ == "__main__":
    main()
