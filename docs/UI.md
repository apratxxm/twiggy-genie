# UI rules

Quiet page, one loud thing: the cart is a restaurant bill. It becomes the tracking ticket after an order.

## Tokens (`web/src/styles.css`)

| Token | Value | Use | Contrast on page / paper |
|---|---|---|---|
| `--page` | `#f3f5f3` | background | |
| `--paper` | `#ffffff` | ticket, cards, fields | |
| `--ink` | `#151815` | text, user bubble (white on it 17.9) | 16.3 / 17.9 |
| `--ink-2` | `#444b45` | secondary text | 8.2 / 9.0 |
| `--leaf` | `#2b6a25` | main action and success only (white on it 6.6) | 6.0 / 6.6 |
| `--amber` | `#7d4e00` | warnings, second confirmation | 6.5 / 7.1 |
| `--red` | `#a3211c` | refusals and errors | 6.9 / 7.5 |
| disabled, placeholder | `#5b625c` | | 5.7 / 6.3 |
| `--edge` | `#6f776f` | control borders | 4.2 / 4.6 |

Type: Mukta (self-hosted; Latin and Devanagari, equal-width digits), weights 400 and 600, sizes 16 / 18 / 22 / 28. Body 18, nothing under 16.

## Rules

- No card grids, hero, eyebrow labels, gradients, emoji, decorative dots or glow.
- Boxes only for the ticket and the confirm card.
- Page content starts on the header's left edge. One side column (360px) from 860px; below that the bill sits behind an always-visible summary bar.
- Tool calls are one line, expandable. Every amount has `₹` and Indian grouping.
- Motion: bill lines settle and the sheet rises, only when reduced motion is off.
- Server, dish and model text is plain text. The only markdown is paragraphs, lists and bold.
- Never show an order as placed without an `order` event or a GET that says so.
