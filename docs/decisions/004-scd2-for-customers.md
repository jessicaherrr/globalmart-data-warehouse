# 004: SCD type 2 for customers

**Status:** accepted

## Context

Customers change their address in the CRM, and some move country: in the generated data, 1,675 of 10,000 customers have more than one version and 295 change country. The CRM only exports current state, so if `dim_customer` simply took the latest export, a customer who moved from Germany to France would take all their past German orders with them, and last year's revenue by customer country would change every time someone moved.

## Decision

Keep full history with a dbt snapshot (`snap_customers`, timestamp strategy on the CRM's `updated_at`) and build `dim_customer` as one row per version with `valid_from` / `valid_to`. `fct_sales` stores the `customer_key` of the version that was current when the order was placed.

The snapshot reads the staging view, so it stores hashed email and phone, never the raw values.

## Consequences

- **A snapshot only sees changes when it runs.** If a customer changes twice between runs, the middle version is lost, and its timestamp along with it. I replayed quarterly exports to build history, and that left 16 of 88,740 order lines attributed to the customer's previous country: customers who moved and then edited their address again in the same quarter. Running the snapshot daily makes this rare. Change data capture from the CRM would remove it entirely.
- **The first version is stretched back to signup.** The first time the snapshot sees a customer may be after they signed up. Orders from that gap would otherwise find no customer row, so version 1 starts at `created_at`. If the customer changed something before that first capture, the gap uses the later values. That is the best available guess, and I'd rather state it than leave orphan facts.
- **The fact join is a range join**, slightly more expensive than an equality join and easy to get wrong. Two tests guard it: versions must not overlap, and `fct_sales` must reconcile to its source line count and total.
- **History makes erasure harder.** A GDPR deletion has to remove the customer's rows from the snapshot too, not just from the CRM. The process is in [cost-and-governance.md](../cost-and-governance.md#right-to-erasure).

## Alternatives considered

**Type 1 (overwrite).** Simpler, and fine for attributes nobody reports historically. I used it for `dim_product`: category and price changes overwrite, because no report needs revenue by last year's category yet.

**Store the country on the order and skip customer history.** `fct_sales.country_code` already is the ship-to country at order time, so revenue by country doesn't need SCD2 at all. Customer-level history is still needed for segmentation (where a customer lived when they bought) and for answering "how many customers did we have in Germany in March". That is why I kept both.

**Build history from a CRM change log.** Better than snapshots, since every change is captured. GlobalMart's CRM doesn't offer one, so snapshotting the export is the option that exists.
