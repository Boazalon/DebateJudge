# Motion bank: family and leakage review

Status: **approved**. Boaz Alon completed the human review on 2026-12-24 and approved the motion bank and the family assignments (every row is `accepted`). An `accepted` row with a `hold` is approved as held in reserve.

The bank has 160 motions in 138 families (`data/motions.csv`). One debate motion per family is used, the first one.

## How to change the bank

A change after approval needs a new review.

1. Read the affected motions in `data/motions.csv`.
2. Change `family_id` to merge or separate motions, set `review_status`, and write reasons in `note`. Write a reason in `hold` to keep a motion out of all splits.
3. Update the splits: `uv run python -m debatejudge.motions split`. Existing assignments stay; only open places are filled, and held families go to reserve. To choose a replacement yourself, set its `split` before running.

The question for every pair: could the winning arguments of one debate be reused directly in the other? If yes, or if unsure, they are one family.

## Families per split and category

Counted by representative motion only (the first of each family).

| Category | train | validation | test | reserve |
|---|---|---|---|---|
| education | 8 | 2 | 3 | 3 |
| technology | 7 | 2 | 3 | 2 |
| environment | 8 | 2 | 3 | 1 |
| health | 8 | 2 | 3 | 2 |
| economy | 7 | 2 | 3 | 0 |
| transport and cities | 7 | 2 | 3 | 0 |
| law and justice | 7 | 2 | 3 | 3 |
| work | 7 | 2 | 3 | 0 |
| culture and media | 8 | 2 | 3 | 2 |
| government and society | 8 | 2 | 3 | 0 |
| **total** | **75** | **20** | **30** | **13** |

## Merges

**m011** (test)
- `m011` Schools should implement a four-day week for students and staff.
- `m070` All companies should be required to adopt a four-day work week.

**m020** (train)
- `m020` Companies should be required to give employees the right to disconnect after work hours.
- `m125` Employers should be banned from contacting employees during their annual leave.

**m049** (train)
- `m049` Governments should ban the sale of sugary drinks to children.
- `m052` Governments should implement a tax on high-calorie junk food.

**m065** (train)
- `m065` Governments should implement a maximum wage to limit income inequality.
- `m123` Companies should be required to implement a maximum ratio between executive and worker pay.

**m077** (train)
- `m077` The government should ban the ownership of more than one residential property.
- `m151` Governments should implement a maximum limit on the size of private land holdings

**m099** (train)
- `m099` Prison systems should prioritize rehabilitation over punishment
- `m108` The legal system should prioritize restorative justice over retributive justice

## Doubtful merges, approved as merged

Merged because of the "if unsure" rule. Separating them adds families to the reserve.

**m009** (train)
- `m009` Education systems should replace textbooks with tablets and digital devices.
- `m131` Public libraries should prioritize digital media over physical books.

**m019** (train)
- `m019` Facial recognition technology should be banned in all public spaces.
- `m029` The use of drones for domestic surveillance should be prohibited.

**m022** (train)
- `m022` The government should provide a universal basic income to offset job losses from automation.
- `m032` Governments should tax robots that replace human workers to fund social services.

**m026** (test)
- `m026` Internet access should be declared a fundamental human right and provided for free.
- `m072` The state should nationalize all essential public utilities.
- `m148` The state should provide free basic internet as a public utility

**m038** (test)
- `m038` Governments should prioritize reforestation over the development of renewable energy infrastructure.
- `m045` Governments should prioritize the protection of existing forests over the creation of new ones.

**m042** (validation)
- `m042` Cities should ban all private vehicles from their downtown centers.
- `m082` Cities should prioritize pedestrian zones over parking spaces.
- `m084` Governments should implement congestion pricing in major cities.
- `m090` The state should prioritize the development of bike lanes over road widening.

**m043** (validation)
- `m043` Governments should provide subsidies for companies that transition to a circular economy model.
- `m079` Governments should abolish all corporate subsidies.

**m046** (train)
- `m046` The use of genetically modified crops should be banned to protect biodiversity.
- `m047` Industrial farming should be replaced by small-scale organic agriculture.

**m056** (test)
- `m056` The government should cap the maximum price of all essential prescription medications.
- `m154` The state should regulate the pricing of all basic food staples

**m057** (validation)
- `m057` Mental health days should be legally recognized as sick leave for all employees.
- `m120` Employers should be legally responsible for the mental health of their employees.

**m074** (train)
- `m074` Minimum wage should be pegged to the local cost of living.
- `m078` Companies should be required to pay a living wage regardless of employee productivity.
- `m124` Remote workers should be paid based on their local cost of living.

**m083** (test)
- `m083` High-speed rail should be prioritized over the expansion of airports.
- `m086` Air travel should be taxed heavily to fund sustainable transport.

## Pairs still flagged by the word-overlap scan

These were read and judged to be different policies (shared words only). The `m059`/`m120` pair shares the topic of mental health but not the policy.

| Score | Motion A | Motion B | Across splits |
|---|---|---|---|
| 0.45 | `m135` Traditional media outlets should be prohibited from owning social media platforms. | `m140` Social media platforms should ban all forms of targeted advertising. | no |
| 0.42 | `m059` Public health campaigns should focus on mental health as much as physical health. | `m120` Employers should be legally responsible for the mental health of their employees. | yes |
| 0.38 | `m018` Social media platforms should be legally responsible for the accuracy of user posts. | `m135` Traditional media outlets should be prohibited from owning social media platforms. | yes |
| 0.36 | `m007` Public funding for higher education should be entirely free for all students. | `m015` Higher education institutions should limit the number of students in each major. | no |
| 0.36 | `m017` Governments should ban the development of fully autonomous lethal weapons. | `m091` Public transport should be fully autonomous to increase efficiency. | no |

## Manual changes

Requested by the management review of 2026-12-24. No API calls.

| Motion | Change | Reason |
|---|---|---|
| `m005` | train → reserve, `hold` set | the case for it is very weak, debates would be one-sided |
| `m004` | reserve → train | replaces `m005` (education) |
| `m021` | train → reserve, `hold` set | rests on a speculative premise |
| `m030` | reserve → train | replaces `m021` (technology) |
| `m032` | merged into family `m022` (test → train) | basic income for automation job losses and a robot tax share the core dispute |
| `m026` | reserve → test, with its members `m072` and `m148` | fills the technology test place left by `m032` |
| `m075` | reworded to "Governments should ban payday loans." | was "Governments should ban the use of predatory payday loans."; "predatory" prejudged the debate |

`m026` was chosen over the other technology reserve, `m024` (genetic enhancement), because `m024` is close to `m058` (embryo screening, train).

The original replies in `data/motion_batches.jsonl` are unchanged.

## Reviewer decisions and known limits

- `m022` (basic income, train) and `m080` (guaranteed job, test) stay **separate families**: different policies, although both answer unemployment.
- `m026` (internet access as a right, test) is **approved as its family's representative**.
- `m024` and `m058` are both about genetics. `m024` is in reserve; merge them before ever using it.
- Economy, transport, work and government have no reserve family left.

## Limits of this review

- The scan compares words only. It missed the duplicate `m026`/`m148` (free internet), which was found by reading.
- The merges and pair judgements were first proposed by the coding assistant; the human review above approved them.
