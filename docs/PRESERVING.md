# Food Preservation Guide

This document describes the interactive preservation tools for canning, herbal preparations, fermentation, and long-term storage provided by the Garden service. All calculations use **only USDA/NCHFP tabulated values** from the National Center for Home Food Preservation (https://nchfp.uga.edu/how/can). No interpolation or estimation is performed. When no tabulated value exists for a food/method/jar size/altitude combination, the tool refuses with a clear error.

---

## Canning

### Altitude-Adjusted Processing Times
- **Water-bath canning**: Only for high-acid foods. Processing time varies by altitude band.
- **Pressure canning**: Required for ALL low-acid foods (vegetables, meats, poultry, seafood, soups, mixed vegetables). Time does not change with altitude; pressure does.
- **Altitude bands (water-bath)**: 0-1000 / 1001-3000 / 3001-6000 / 6001+ ft
- **Altitude bands (pressure, dial gauge)**: 0-2000 / 2001-4000 / 4001-6000 / 6001-8000 ft
- **Altitude bands (pressure, weighted gauge)**: 0-1000 / 1001+ ft

### Supported Foods (Water-Bath)
| Food | Pint (0-1000ft) | Quart (0-1000ft) | Headspace | Acid Required |
|------|-----------------|------------------|-----------|---------------|
| Tomato, crushed (hot) | 35 min | 45 min | 1/2 in | Yes |
| Tomato, whole/halved in water | 40 min | 45 min | 1/2 in | Yes |
| Tomato sauce | 35 min | 40 min | 1/4 in | Yes |
| Applesauce | 15 min | 20 min | 1/2 in | No |
| Peaches, halved/sliced (hot) | 20 min | 25 min | 1/2 in | No |
| Peaches, halved/sliced (raw) | 25 min | 30 min | 1/2 in | No |
| Pears, halved | 20 min | 25 min | 1/2 in | No |
| Apples, sliced (hot) | 20 min | 20 min | 1/2 in | No |
| Whole berries (hot) | 15 min | 15 min | 1/2 in | No |
| Whole berries (raw) | 15 min | 20 min | 1/2 in | No |

### Supported Foods (Pressure Canning)
| Food | Pint | Quart | Headspace | Dial Gauge PSI (0-2000ft) |
|------|------|-------|-----------|---------------------------|
| Green beans | 20 min | 25 min | 1 in | 11 PSI |
| Carrots | 25 min | 30 min | 1 in | 11 PSI |
| Corn, whole kernel | 55 min | 85 min | 1 in | 11 PSI |
| Potatoes, white (hot) | 35 min | 40 min | 1 in | 11 PSI |
| Meat/poultry strips or cubes | 75 min | 90 min | 1 in | 11 PSI |
| **Poultry/rabbit strips or cubes** | **75 min** | **90 min** | **1 1/4 in** | **11 PSI** |
| Meat stock | 20 min | 25 min | 1 in | 11 PSI |
| Chicken/turkey stock | 20 min | 25 min | 1 in | 11 PSI |

### Acid goes into the jar BEFORE filling
- Acidification is step 3 in the checklist, before filling jars
- Step "Heat food" invented 15 minute timer has been removed — follow the recipe instead

### Acidification (Tomatoes & Figs)
Required for all tomato items and figs in water-bath canning:
- Bottled lemon or lime juice: 1 tbsp per pint, 2 tbsp per quart
- Citric acid: 1/4 tsp per pint, 1/2 tsp per quart
- 5% vinegar: 2 tbsp per pint, 4 tbsp per quart

### Jar Sterilization
Sterilize jars **only when processing is under 10 minutes**:
- Boil 10 minutes at sea level
- Add 1 minute per additional 1000 ft above 1000 ft

### Cooling & Seal Check
- Cool 12 to 24 hours at room temperature
- Test seals: press center of lid — should not flex
- Unsealed jar: reprocess within 24 hours, refrigerate, or freeze
- **24-hour seal-check reminder** is set 24 h after the processing step is finished (via the `processing_finished_at` input), never from today's date

### Checklist Steps (step-by-step canning checklist)
- Building the checklist starts nothing — no timers open on checklist open
- Each timed step gets its own "Start timer" button that starts only that timer, through a new endpoint that looks the minutes up on the server again and never trusts minutes sent by the browser. Pressing twice must not make two timers. Show a running state, and say so plainly if the timer could not be set.
- The processing timer's button reads "Water is at a full boil, start timing" for boiling water and "Pressure is at N psi, start timing" for pressure.
- Steps can be ticked off, and ticks survive leaving the page and coming back.
- When the processing step is finished, a "Processing finished" button sends that moment and sets the 24 hour seal check reminder.

### Rule of Thumb (for foods NOT in USDA tables)
- Only for boiling-water recipes of high-acid kind (jam, jelly, fruit preserve, vinegar pickles)
- Recipe's own sea-level time must be 20 minutes or less
- Add 1 minute per 1000 ft above 1000 ft, rounded **UP** to next whole 1000 ft
- Labeled: "Rule of thumb, not a published time"
- **Refused for**: longer times, anything in USDA tables, tomatoes, all low-acid foods
- Implemented at `POST /api/garden/preservation/canning/rule-of-thumb`

---

## Herbal Preparations

### Tinctures
- Dried herb: 1:5 (herb weight : alcohol volume)
- Fresh herb: 1:2
- Alcohol type: typically vodka (40-50% ABV)

### Oxymels
- Honey : vinegar = 1:1 (volume : volume)
- Herb infused into the mixture

### Glycerites
- **Dried herb**: 1 part herb (oz) to 5 parts liquid (fl oz), the liquid being 75% glycerin and 25% water
- **Fresh herb**: 1 part herb (oz) to 2 parts liquid (fl oz), 100% glycerin
- Never return a mix under 60% glycerin
- Alcohol-free alternative to tinctures

### Infused Oils
- **Dried herb**: 1 oz herb to 5 fl oz oil
- For **skin use such as salves** (not culinary)

### Salves
- Infused oil : beeswax = 4:1 (volume : weight)
- Plus 5% essential oils by volume of oil

### Maceration Countdown
- Default: 14 days from start date (max 90)
- Daily shake: every day from day 1 through the strain date
- Strain date = end date
- Reminders sent via the existing notice path (`services.common.notify`) with `link=`

---

## Fermentation

### Lacto-Fermentation Brine Calculator
- **Sauerkraut**: about 2.25-2.5% of the **CABBAGE weight** (NCHFP: 3 tablespoons canning salt per 5 lb cabbage) — https://nchfp.uga.edu/how/ferment/recipes/sauerkraut/
- **Dill pickles**: per 4 lb pickling cucumbers, 1/2 cup salt, 1/4 cup vinegar (5%), 8 cups water (NCHFP) — https://nchfp.uga.edu/how/ferment/recipes/dill-pickles/
- Salt type: **canning or pickling salt**
- Results in grams, ounces, and cups
- Method named in output: "cabbage_weight" (sauerkraut) or "dill_pickle_recipe" (dill pickles)

---

## Dehydration

| Food Type | Temperature Range | Typical Time | Source |
|-----------|------------------|--------------|--------|
| Herbs | 95-115°F (up to 125°F in humid areas) | 1-4 hours | NCHFP "Drying Herbs" (https://nchfp.uga.edu/how/dry/recipes/herbs/) |
| Fruits | **Follow NCHFP page** - varies by specific food | Varies | NCHFP "Drying Fruits and Vegetables" (https://nchfp.uga.edu/how/dry/drying-general/drying-fruits-and-vegetables/) |
| Vegetables | **Follow NCHFP page** - varies by specific food | Varies | NCHFP "Drying Fruits and Vegetables" (https://nchfp.uga.edu/how/dry/drying-general/drying-fruits-and-vegetables/) |
| **Meat (beef, venison, etc.)** | **140°F** (dryer temp) | **10-24 hours** (less if heated in marinade; first check after 3 hrs) | **NCHFP "Making Jerky" (https://nchfp.uga.edu/how/dry/recipes/jerky/); USDA FSIS "Jerky and Food Safety"** |
| **Poultry** | **140°F** (dryer temp) | **10-24 hours** (less if heated in marinade; first check after 3 hrs) | **NCHFP "Making Jerky" (https://nchfp.uga.edu/how/dry/recipes/jerky/); USDA FSIS "Jerky and Food Safety" (poultry 165°F internal)** |

### Critical Safety Step for Meat & Poultry
**Meat:** Heat strips in marinade before drying, OR heat in 275°F oven for 10 minutes after drying (strips up to 1/4 inch) to 160°F internal (USDA FSIS "Jerky and Food Safety"; NCHFP "Making Jerky"). Then dry at 140°F.
**Poultry:** Heat to 165°F internal temperature BEFORE dehydrating (USDA FSIS "Jerky and Food Safety"). Then dry at 140°F.

### Doneness Tests
- **Herbs:** Crumble easily and stems snap
- **Meat & Poultry (jerky):** Test piece cracks but does not break when bent; keeps 2 weeks at room temperature in sealed container
- **Fruits & Vegetables:** Follow the NCHFP page for the specific food's doneness test

---

## UI: Garden Page — Preservation Tab

The Garden page includes a **Preservation** tab with interactive calculators for all the above tools. Each calculator:

1. **Validates inputs** against USDA tables
2. **Shows clear errors** when no tabulated value exists
3. **Displays results** with source citations (USDA/NCHFP)
4. **Provides copy-to-clipboard** for easy reference
5. **Integrates with shopping list** for supplies

### Calculators Available

#### Canning
- **Altitude-Adjusted Processing Time**: Select food, method, jar size, altitude → get exact USDA time
- **Batch Acidification**: Calculate total acid needed for a batch of jars
- **Canning Checklist**: Step-by-step guide with timer sync and 24h seal-check reminder

#### Herbal Preparations
- **Tincture Ratio**: Dried (1:5) or fresh (1:2)
- **Oxymel Ratio**: Honey:vinegar 1:1
- **Glycerite Ratio**: Dried herb 1:5 (75% glycerin/25% water), Fresh herb 1:2 (100% glycerin)
- **Infused Oil Ratio**: Dried herb 1 oz : 5 fl oz oil (for skin use/salves)
- **Salve Ratio**: Oil:beeswax 4:1 + 5% essential oils
- **Maceration Countdown**: Start date, days, shake reminders, strain date

#### Fermentation & Storage
- **Brine Calculator**: Lacto-fermentation salt amounts (sauerkraut 2.25-2.5% cabbage weight; dill pickles per NCHFP recipe: 1/2 cup salt, 1/4 cup vinegar (5%), 8 cups water per 4 lb cucumbers)
- **Dehydration Guide**: Temperature and time by food type (meat/poultry require pre-heat step)

#### Supplies
- **Preservation Supplies**: Categorized list (Jars & lids, Acid & safety, Freezer, etc.) with checkboxes to add to family shopping list

---

## API Endpoints

All endpoints require authentication via the Gateway (Bearer token). The Gateway forwards `X-User-Id`, `X-User-Role`, `X-Is-Admin`, `X-Family-Manage` headers.

### Canning
```http
POST /api/garden/preservation/canning/altitude-adjusted
  { food, method, jar_size, altitude_ft, gauge_type? }
  → { method, food, jar_size, altitude_ft, altitude_band, base_processing_min,
      adjusted_processing_min, acidification_needed, acid_type, acid_amount,
      headspace_inches, pressure_psi, gauge_type, source,
      rule_of_thumb, rule_of_thumb_note }

POST /api/garden/preservation/canning/rule-of-thumb
  { kind, sea_level_time_min, altitude_ft }
  → { method, food, jar_size, altitude_ft, altitude_band, base_processing_min,
      adjusted_processing_min, headspace_inches, source,
      rule_of_thumb, rule_of_thumb_note, note }

POST /api/garden/preservation/canning/acidification
  { food, jar_size, batch_jars }
  → { method, food, jar_size, acidification_needed, acid_type, acid_amount, source }

POST /api/garden/preservation/canning/checklist
  { method, food, jar_size, altitude_ft, processing_finished_at?, gauge_type? }
  → { method, food, jar_size, altitude_ft, altitude_band, processing_min,
      headspace_inches, pressure_psi, gauge_type, note, steps[], seal_check_date }
```

### Herbal Preparations
```http
POST /api/garden/preservation/tincture      { herb, herb_form, herb_weight_oz, alcohol_type? }
POST /api/garden/preservation/oxymel        { herb, honey_fl_oz }
POST /api/garden/preservation/glycerite     { herb, herb_form, herb_weight_oz }
POST /api/garden/preservation/infused-oil   { herb, herb_form, herb_weight_oz }
POST /api/garden/preservation/salve         { oil_fl_oz }
POST /api/garden/preservation/maceration    { start_date?, days? }
```

### Fermentation & Storage
```http
POST /api/garden/preservation/brine         { vegetable, water_weight_g, brine_strength?,
                                               include_vegetable_weight?, vegetable_weight_g? }
POST /api/garden/preservation/dehydration   { food_type }   (refused for unknown food types)
```

### Supplies
```http
GET /api/garden/preservation/supplies
  → [{ category?, category_key?, match_keywords?, supply?, method?, label? }]
```

---

## Safety Notes

### Botulism Risk
- **NEVER** water-bath can low-acid foods (vegetables, meats, soups, beans, corn, potatoes, stocks)
- Low-acid foods **MUST** use pressure canning with tested USDA/NCHFP/Ball recipes
- Tomatoes and figs **REQUIRE** added acid for water-bath canning
- When in doubt, follow a tested recipe — do not improvise

### Data Integrity
- All processing times come directly from USDA Complete Guide to Home Canning (2015) / NCHFP
- Source URL: https://nchfp.uga.edu/how/can
- No interpolation, no estimates, no "close enough" values
- If a food/jar/altitude combination is not in the tables, the tool refuses

### User Responsibility
- Verify your altitude with a reliable source
- Use tested recipes for any food not in our tables
- Check seals after 24 hours
- Label and date all preserved foods
- Store in cool, dark place; use within recommended timeframes

---

## Testing

### Unit Tests (Python)
```bash
cd /app/data/curator/worktrees/SharedLLM-tf-17a5e14a
python -m pytest tests/unit/test_preservation_tools.py -v
```
Covers:
- Every cell of every published table above (water-bath: 10 foods × 2 jars × 4 bands; pressure: 7 foods × 2 jars)
- Each band boundary (1000/1001, 3000/3001, 6000/6001, 2000/2001, 8000/8001, 1000/1001 weighted)
- Every refusal (unknown food, low-acid for water-bath, altitude out of range, invalid jar, half-pint jar sizes, unknown brine strength, zero/negative/NaN/huge inputs, unknown dehydration types)
- Brine and ratio numbers (1000 g water at 2.5% = 25 g salt) — updated for cabbage weight method
- Rule-of-thumb for high-acid-kind BW recipes NOT in the table (refusals, rounding **UP**, label)
- Checklist uses looked-up time, correct method, headspace, timers, 24h seal check set from processing-finished-at

### E2E Tests (Playwright)
```bash
cd /app/data/curator/worktrees/SharedLLM-tf-17a5e14a/services/ui
npx playwright test e2e/layout/garden.spec.ts
```
Covers:
- Garden page loads with all tabs
- Preservation tab renders all calculators
- Canning altitude-adjusted calculator works with mocked API
- Herbal preparation calculators work
- Brine calculator works with test case (1000g water, 2.5% = 25g salt) — updated for cabbage weight
- Supplies can be added to shopping list

---

## Files

### Backend (Python)
- `services/garden/preservation_tools.py` — All calculator logic
- `services/garden/preservation_combos.json` — USDA/NCHFP data tables (source URL beside each entry)
- `services/garden/main.py` — FastAPI endpoints at `/preservation/*`
- `tests/unit/test_preservation_tools.py` — Unit tests

### Frontend (TypeScript/React)
- `services/ui/src/components/garden/PreservationToolsPanel.tsx` — Main UI component
- `services/ui/src/pages/Garden.tsx` — Garden page with Preservation tab
- `services/ui/src/types/api.ts` — TypeScript interfaces for all endpoints
- `services/ui/src/services/api.ts` — API client methods
- `services/ui/e2e/layout/garden.spec.ts` — E2E tests with mocks

### Data
- `services/garden/preservation_combos.json` — USDA tables with source URLs
  - `usda_canning_tables.water_bath_canning.processing_times_min`
  - `usda_canning_tables.pressure_canning.processing_times_min`
  - `usda_canning_tables.acidification.per_jar`
  - `usda_canning_tables.jar_sterilization`
  - `usda_canning_tables.low_acid_foods`
  - `usda_canning_tables.high_acid_foods`

---

## Future Enhancements

- [ ] Pressure canning of tomatoes and fruit (not in USDA data — currently refused)
- [ ] Batch size calculator from harvest forecast
- [ ] Integration with pantry goals (auto-suggest preservation methods)
- [ ] Printable checklist PDF export
- [ ] Voice-guided checklist via Jarvis