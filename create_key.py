"""Create API keys. The raw key is printed once and never stored; save it when shown.

  python3 create_key.py --team hr --label "alice laptop"
  python3 create_key.py --seed-dev        # hr_key, finance_key, general_key + one revoked key
  python3 create_key.py --revoke key_ab12cd34ef56
"""
import argparse

from auth import TEAMS, _load, create_key, revoke, store_path

DEV_KEYS = [("hr", "hr_key", False), ("finance", "finance_key", False),
            ("general", "general_key", False), ("finance", "revoked_key", True)]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--team", choices=TEAMS)
    g.add_argument("--seed-dev", action="store_true", help="create the four dev/test keys")
    g.add_argument("--revoke", metavar="KEY_ID")
    p.add_argument("--label", default="")
    args = p.parse_args()

    if args.revoke:
        print("revoked" if revoke(args.revoke) else f"no key with id {args.revoke}")
        return
    if args.team:
        key_id, raw = create_key(args.team, args.label)
        print(f"{key_id}  team={args.team}  label={args.label!r}\n{raw}")
    else:
        existing = {r["label"] for r in _load()}
        for team, label, revoked in DEV_KEYS:
            if label in existing:
                # The raw key cannot be shown again: only its hash was kept.
                print(f"{label:<12} already exists, skipped (revoke it and re-seed for a new one)")
                continue
            key_id, raw = create_key(team, label, revoked=revoked)
            print(f"{label:<12} {key_id}  team={team:<8}{' REVOKED' if revoked else ''}\n  {raw}")
    print(f"\nStore: {store_path()}  (hashes only; the raw keys above are not saved anywhere)")


if __name__ == "__main__":
    main()
