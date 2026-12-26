# The records it needs

Only `items` is required. Every other table makes more lines go through without a person. A table can be a CSV or Excel
export, a REST call or a query to your own database (`erp/database.yaml` has examples); `config.yaml` says which. Column
names have to be the ones below: rename them in the export, or with `AS` in the query.

Run `partsmatch check -c my-company/config.yaml` after every change. It says how many items are in each family, which
parts are in the records twice, and which words in your descriptions it does not understand. Those words are the most
useful thing to look at first: each one keeps items from being matched without a person.

## items

| Column | Needed | Meaning |
|---|---|---|
| `item_number` | yes | your number |
| `description` | yes | your text, however short: `HHCS 3/8-16X1 GR5 ZP` |
| `brand` | if the maker matters | bearings, belts, tools. A customer who names another maker is asked |
| `manufacturer_part_number` | helps most | the maker's number |
| `former_number` | | your old number |
| `family` | | overrides the family worked out from the description (`screw`, `bearing`, ...) |
| `uom` | | the unit you stock and count in, `EA` if empty |
| `box_quantity`, `pack_quantity`, `case_quantity` | | pieces in a box, pack, case. Without them "2 boxes" becomes a question |
| `sell_multiple` | | the item is only sold in multiples of this |
| `list_price`, `price_per` | for quotes | the price, and for how many: 1, 100 or 1000 |
| `cost` | for margins | cost of one unit |
| `lead_time_days` | | used when stock is short |
| `status`, `replaced_by` | | anything but `ACTIVE` is not sold; the item that takes its place is proposed to a person |

## customers and suppliers

`customers`: `customer_id`, `name`, `email_domain`, `warehouse` (ships from there first), `discount_pct` (off list).
`suppliers`: `supplier_id`, `name`, `email_domain`.

## numbers other people use

| Table | Columns |
|---|---|
| `customer_items` | `customer_id`, `customer_part_number`, `item_number` |
| `supplier_items` | `supplier_id`, `supplier_part_number`, `item_number`, `cost`, `cost_per` (1, 100, 1000) |
| `cross_references` | `their_number`, `item_number`, and for people `seller` |

A number never wins over the description beside it. When they disagree, a person sees both.

## prices, stock, history

| Table | Columns |
|---|---|
| `customer_prices` | `customer_id`, `item_number`, `price`, `price_per`, `valid_to` (empty: no end) |
| `stock` | `item_number`, `warehouse`, `bin`, `on_hand`, `reserved`; one row for each bin or warehouse |
| `history` | `customer_id`, `item_number`, `date`, `quantity`: what each customer bought. It orders the choices shown to a person and never settles a match by itself |
