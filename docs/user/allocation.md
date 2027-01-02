# Categories and targets {#categories}

## Build the strategic tree {#targets}

Open **Rebalance → Targets**. In an older workspace, review the preview for
enabling strategic allocation before saving. The app preserves legacy target
cells; it does not infer a global plan from current market values.

Choose an **Allocation category**, then **Edit targets**. Overview opens the same
editor for its selected category. **Portfolio** shows top-level categories. Within
a category, the rows are its immediate subcategories and directly owned holdings.

Category and position targets are percentages of their parent. For example,
a category targeting 40% of Portfolio and an investment targeting 25% within it
imply a 10% portfolio target. **Save** applies a complete 100% split. **Save incomplete
split** stores unfinished capital targets for later. Blank means unspecified and
zero means an explicit zero target. Rebalancing requires complete targets for the
scope being planned. A zero-share investment can keep a blank target after a sale.
Enter a positive target to include it in a future purchase. A holding that still
has units needs a target in a member-target category.

Open **Manage categories → Edit categories** to change names and parents.
**Back to targets** returns to the selected category. In **Category settings**,
**Protect from selling** takes effect immediately and also covers descendants. Save new categories before selecting them as parents. Move child
categories and investments before deleting a parent. **Manage categories → Move positions** lets you reassign holdings. In older
category portfolios, you can review moves to different destinations in one draft.
Saving a percentage edit preserves the workspace's existing allocation version.

When moving a position with an assigned target, choose **Keep percentages** or
**Clear targets**. A kept percentage uses its new category as the denominator.
Review the destination's total after the move. Zero-quantity positions can carry nonzero targets for
future investments. Empty categories retain their targets without artificial
chart area.

## Flexible categories

Select the parent, then use **Create category from selection** next to its
target split to combine directly held investments. The new group opens after saving.
Review the name and combined target before saving. A complete set of existing
member targets supplies the initial combined target; otherwise it stays blank.
The investments retain their quantities, costs and histories.

A category containing investments directly can use **Flexible** internal
allocation. Only its combined target matters; differing member weights do not
trigger internal rebalancing. Set **Buy priority** and **Sell priority** separately,
using rank 1 for the first choice. You can stop there or give further choices
consecutive ranks 2, 3 and so on. Unranked investments, including new members,
share the lowest priority. The planner can use any of them if higher-ranked
choices are unavailable or limited. With multiple tradable members and no
rank for a direction, category planning skips those trades. A single member
needs no ordering.

Select the flexible category or choose **Buy and sell priorities** on its parent row
or in Overview. **Save priorities** stores the order. **Cancel** restores the saved ranks.
**Edit parent split** changes the group’s share alongside its siblings. A missing
priority in Plan links to the group with **Set buy priority** or **Set sell priority**.

For a category without subcategories, **Category settings → Switch to flexible**
changes the allocation method. To switch back, choose **Review member targets**.
Saving the complete split replaces the priorities.

**Manage categories → Move positions** changes investment assignments. To dissolve a category,
move its positions out, then delete the empty category.

Switching to Flexible preserves saved member target numbers but stops using them.
Switching back to **Member targets** requires reviewing a complete 100% split.
Those numbers may have had a different denominator before the category was created.
Categories containing subcategories use Member targets.

## Read the Overview {#overview}

Select a category to focus its chart, allocation table and positions. Current
and target percentages use the selected category as their denominator. **Up one level**,
the category selector, or the chart center returns to a parent. Parent rows
include descendants: adding parent and child values double-counts them.
Missing prices suppress complete percentages; the chart represents known value.
Exposure filters and ETF expansion do not alter strategic ownership.
Choose **Fullscreen** in the upper-right corner of an Allocation or Performance
chart to enlarge it. **Close fullscreen** restores the chart to its original size.
Selecting a category in the enlarged Allocation chart opens its Overview with
the chart, table and positions in scope.

Under **Rebalance → Targets**, select a subcategory and open **Category settings → Show members individually in parent charts**.
You can also open **Category settings** from the selected category in Overview.
The chart preference saves immediately.
It starts on for a subcategory with a blank parent target and off for a defined target, including zero.
Later target edits preserve the choice. The parent chart can show individual investments alongside
the parent's direct holdings. Click a displayed member to open its subcategory and see the group’s allocation.
Inside that subcategory, click the investment to open its details.

The allocation chart and table show each multi-leg option strategy once. Capital allocation uses the net market value of its legs. Market exposure uses their net delta-adjusted exposure. Open the strategy to inspect its contracts.

The allocation table shows immediate subcategories alongside directly owned investments.
Category rows start collapsed. Open a row's chevron to reveal its investments
and subcategories, slightly indented beneath the combined value and target.
Closed positions are hidden in expanded and flattened groups unless **Show sold positions** is enabled under **App menu → Settings**. Their history and targets are preserved.
Allocation and Positions show account names only to distinguish otherwise identical investments.
Hover over an investment name to see its account.
Expansion changes only the table; the chart, selection and percentage denominator
stay unchanged. Sorting keeps members beneath their category. Click an investment
to open its details. Member rows are included in their parent totals, not additional
allocation. Flexible members have blank targets; explicit member targets are
expressed as percentages of the selected scope.
For sorting across groups, enable **Flatten groups** beside the table heading. This lists all source positions in the selected scope,
including descendant categories. Only the table changes; the chart keeps its hierarchy.
The option is remembered per workspace. Account rows remain distinct, and the selection,
percentage denominator and allocation measure stay unchanged. This does not expand ETFs.

Explicit investment targets multiply through the category path into the selected
scope. Members of flexible categories have no individual target or gap. The flat
table identifies their owning category; navigate there or turn off Flatten groups
to inspect the shared target.

With leverage enabled, **Market exposure** is the first and default allocation
view in Overview. It shows current exposure value, current share, target share and **Gap (pp)**, where
positive means overweight (current minus target). **Capital allocation** remains
available with its own capital targets; exposure targets are not cash targets.
When no separate exposure policy is saved, Market exposure compares against your
existing category and position target percentages. For example, 35% current
exposure against a 40% target gives a −5 pp gap. This composition comparison
requires no target leverage multiple and does not create target currency amounts
or change saved percentages. A separately saved market-exposure policy takes
precedence; an equity-only or invalid policy is not replaced by this fallback.
Use **Edit targets** beside either table heading for a compact editor of the selected
category’s target percentages. A complete split totals 100%. **Cancel** discards the edits. A group with one shared target opens its parent’s split.
At Portfolio scope, a saved exposure policy also offers its total exposure
multiple. **Manage targets** opens the full configuration for policy settings,
category structure and member priorities. With unsaved edits, **Discard edits & manage targets** opens the saved configuration.
Hover over the heading for its measure definition. Exposure targets are a separate policy under
**Rebalance → Targets → Exposure mix**. Select a hierarchy level and choose
**Edit targets** for a saved policy. At Portfolio, the same editor sets the total
multiple. **Configure exposure targets** sets the universe, weight convention and
optional member breakdown. Creating or replacing a policy previews all required
weights together before saving. Capital targets stay unchanged.

Target amounts always use the saved whole-portfolio policy. Within a selected
category, current percentages divide by its current exposure, and target
percentages divide by its desired exposure. The Overview gap is the difference
between these displayed percentages. Monetary exposure gaps in Rebalance remain
target minus current exposure; they are not cash purchase budgets. Signed exposures stay
signed, and percentages are unavailable when their total is zero or negative.
For a separate saved exposure policy, combined category targets do not imply individual
position targets. Those members remain blank in expanded and flat views. Explicit
investment exposure targets appear in both views, expressed in the selected scope.

Choose **Categories and investments within each parent** in the exposure target editor
to assign targets to subcategories and directly owned investments side by side.
Their shares must total 100% within each parent. Flexible categories retain one combined
exposure target. For other categories without subcategories, **Categories with individual
exposure targets** optionally enables a member split. Exposure targets remain independent
of capital targets; changing a chart measure does not activate a planning policy.
If the plan uses exposure targets, choose **Use category targets**
under **Rebalance → Targets**. To remove the
saved exposure policy, open **Configure exposure targets → Clear exposure targets**
and review the confirmation.

Existing leaf and category-only policies retain their saved meaning. If grouping or moving
positions makes one invalid, select the mixed convention and explicitly save the new
split in the editor. No targets are silently redistributed. Moved, missing or newly added
investments in a scope with individual targets require review, including zero balances.
For a leaf-based policy, **Configure exposure targets → Edit whole-portfolio leaf shares**
opens all leaves against a single portfolio denominator. This also lets you give
a zero-budget branch an explicit split. A saved equity-only policy is labeled as
such and is not compared against the broader Market exposure view. Switching its
universe to Total market requires an explicit save in the exposure target editor.

Data-coverage details appear when hovering over category names. Unassigned means
no strategic category is assigned; an empty zero-value/zero-exposure row is hidden.
Offsetting long and short exposures remain represented even if their net is zero.
The **Notifications** bell beside **App menu** holds stale ETF snapshots, manual-price notices,
valuation/performance gaps and refresh problems. Tooltips explain metrics and
table columns without adding paragraphs to the overview.
A dot marks unread notices. Opening the panel marks current notices as seen;
new, changed or recurring notices light it again. Seen state is separate per
portfolio for the current browser session; notices remain available after reading.

## Analytical labels are separate {#classifications}

Strategic categories are a non-overlapping ownership tree. Analytical taxonomies
can describe several aspects of the same asset, such as sector, theme and
geography. Edit `classifications.yaml` in the private workspace for these labels.
Back it up first and preserve asset IDs. An invented example for an instrument
whose ID is `example-company`:

```yaml
example-company:
  classifications:
    sector:
      - [Industry, Example services]
    theme:
      - [Example theme, Example activity]
```

Taxonomy names and depths are flexible. An asset assigned to several distinct
paths splits its value equally among them; repeated identical paths are ignored.
Full paths distinguish identically named nodes under different parents. Missing
membership becomes **Unclassified**. An **Assigned here** chart leaf preserves
value attached directly to an internal node. An empty file mapping `{}` is valid.

Legacy workspaces without strategic allocation use whole-portfolio position
targets in `target_allocation`. **Edit targets** opens that whole-portfolio split
from Overview or Rebalance. Editing it keeps the workspace in its legacy format.
Filtered legacy targets retain their original portfolio basis. Review migration in Targets before relying on category-relative
planning. See [Exposure](exposure.md#filters) for analytical filtering.

## Futures strategies

A shared futures strategy has one capital category. Products retain their own exposure categories. With [futures targets](rebalance.md#plan-a-contribution-with-futures) enabled, a 70/30 split on €100,000 equity after a €20,000 reserve targets €56,000 and €24,000.
