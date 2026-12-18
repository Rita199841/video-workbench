# Universal Content & Commerce Metric Dictionary

Keep one entity grain, one market, one currency, and one observation window per comparison.

| Metric | 中文 | Definition (Numerator / Denominator) |
| --- | --- | --- |
| Impressions | 展示次数 | Total times content was served. |
| Views | 播放次数 | Total content views under the platform's counting rule. |
| Hook Retention | 开头留存 | Share of viewers still watching at the chosen hook timestamp. |
| Average Watch Time | 平均观看时长 | Total watch time / matching view denominator. |
| Completion Rate | 完播率 | Completed views / views (paired non-missing rows). |
| Engagement Rate | 互动率 | Relevant interactions / reach or views (state denominator). |
| Product Click Rate | 商品点击率 | Product clicks / views or impressions (state denominator). |
| Conversion Rate | 转化率 | Paid orders or orders / product clicks. |
| GMV | 成交总额 | Gross merchandise value within one attribution window. |
| Refund Rate | 退款率 | Refunded orders / paid orders. |
| Cost per Accepted Delivery | 合格交付均摊成本 | Net AI cost (total minus refunds) / accepted deliveries. |

## Core Guardrails
- Never sum platform-attributed GMV across overlapping reporting windows.
- Never rewrite missing data as `0`, and never treat observed `0` as missing.
- Never claim statistical winners from a single post.
- Always compare 24h, 72h, and 7d cohorts separately.
