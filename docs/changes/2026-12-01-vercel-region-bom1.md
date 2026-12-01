# Pin backend Vercel functions to bom1

## What changed
- Added `vercel.json` at the backend root with `"regions": ["bom1"]`, so new production deployments of `ogera-crm-backend` run in Mumbai instead of `iad1` (Washington DC).
- No code changes.

## Access / data impact
- No role, auth or data change.
- Affects where the API runs. Every database call goes to the Hostinger PostgreSQL server (`POSTGRES_HOST` in `.env`), so the region determines the network distance for each query.
- Takes effect only on the next production deployment. The current deployment (`dpl_DTnkQBu4Qi3x4Byq83da1zpgTC4o`) still runs in `iad1`.

## Verification
- Confirmed via the Vercel API that the current production deployment reports `regions: ["iad1"]`.
- `python -c "import main"` with `.venv` succeeds.
- Not verified: the region after the next deployment, and that Hostinger is actually in India. A 47 ms ping from the development machine suggests it, but this is unconfirmed. Check the VPS location before relying on `bom1`.
- Not run: pytest. The first attempt hung past 120 s and was stopped. It was started against the project venv and may touch the live database, so it needs a deliberate run against a local or SQLite database.

## Known issues or not done yet
- The local `.vercel/project.json` links to a project ID (`prj_C8Jo280rLIajEFcboto8d4Ls7HbT`) that does not exist under the team. The live backend is `ogera-crm-backend` (`prj_gZXPVhTksDkARbXiVXvE60t1xUD3`). Not changed in this commit.
- Vercel function regions are configured per project. Confirm the `regions` value applies after a deploy, using the deployment's `regions` field.
- Related: `f504ff8` (dashboard query batching) is on this branch but may not be in the deployed build.
