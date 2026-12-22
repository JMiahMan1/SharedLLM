# Plant Care & Preservation Documentation

This document describes the plant care and preservation features of the Garden service, including the interactive preservation tools for canning, herbal preparations, fermentation, and long-term storage.

## Overview

The Garden service provides a complete plant care system with:
- Species-smart care scheduling (watering, fertilizing, etc.)
- Harvest tracking and preservation planning
- Interactive preservation calculators based on USDA/NCHFP published tables
- Shopping list integration for supplies
- Skylight chore chart integration for care reminders

---

## Preservation Tools

All preservation calculations use **only USDA/NCHFP tabulated values** from the National Center for Home Food Preservation (https://nchfp.uga.edu/how/can). No interpolation or estimation is performed. When no tabulated value exists for a food/method/jar size/altitude combination, the tool refuses with a clear error.

### Canning

#### Altitude-Adjusted Processing Times
- **Water-bath canning**: Only for high-acid foods. Processing time varies by altitude band.
- **Pressure canning**: Required for ALL low-acid foods (vegetables, meats, poultry, seafood, soups, mixed vegetables). Time does not change with altitude; pressure does.
- **Altitude bands (water-bath)**: 0-1000 / 1001-3000 / 3001-6000 / 6001-10000 ft
- **Altitude bands (pressure, dial gauge)**: 0-2000 / 2001-4000 / 4001-6000 / 6001-8000 / 8001-10000 ft
- **Altitude bands (pressure, weighted gauge)**: 0-1000 / 1001-10000 ft

#### Supported Foods (Water-Bath)
| Food | Pint (0-1000ft) | Quart (0-1000ft) | Headspace | Acid Required |
|------|-----------------|------------------|-----------|---------------|
| Tomato, crushed (hot) | 35 min | 45 min | 1/2 in | Yes |
| Tomato, whole/halved in water | 40 min | 45 min | 1/2 in | Yes |
| Tomato juice | 35 min | 40 min | 1/2 in | Yes |
| Tomato sauce | 35 min | 40 min | 1/4 in | Yes |
| Applesauce | 15 min | 20 min | 1/2 in | No |
| Apple juice | 5 min | 10 min | 1/4 in | No |
| Berry jam | 5-10 min | 10-15 min | 1/4 in | No |
| Dill pickles | 10 min | 15 min | 1/2 in | No |
| Bread & butter pickles | 10 min | 15 min | 1/2 in | No |
| Pickled peppers | 10 min | N/A | 1/2 in | No |
| Salsa | 15 min | 20 min | 1/2 in | Yes |
| Peaches, halved/sliced (hot) | 20 min | 25 min | 1/2 in | No |
| Peaches, halved/sliced (raw) | 25 min | 30 min | 1/2 in | No |
| Pears, halved | 20 min | 25 min | 1/2 in | No |
| Apples, sliced (hot) | 20 min | 20 min | 1/2 in | No |
| Whole berries (hot) | 15 min | 15 min | 1/2 in | No |
| Whole berries (raw) | 15 min | 20 min | 1/2 in | No |
| Fruit puree | 15 min | 20 min | 1/2 in | No |

#### Supported Foods (Pressure Canning)
| Food | Pint | Quart | Headspace | Dial Gauge PSI (0-2000ft) |
|------|------|-------|-----------|---------------------------|
| Green beans | 20 min | 25 min | 1 in | 11 PSI |
| Carrots | 25 min | 30 min | 1 in | 11 PSI |
| Corn, whole kernel | 55 min | 85 min | 1 in | 11 PSI |
| Potatoes, white (hot) | 35 min | 40 min | 1 in | 11 PSI |
| Meat/poultry strips or cubes | 75 min | 90 min | 1 in | 11 PSI |
| Meat stock | 20 min | 25 min | 1 in | 11 PSI |
| Chicken/turkey stock | 20 min | 25 min | 1 in | 11 PSI |

#### Acidification (Tomatoes & Figs)
Required for all tomato items and figs in water-bath canning:
- Bottled lemon or lime juice: 1 tbsp per pint, 2 tbsp per quart
- Citric acid: 1/4 tsp per pint, 1/2 tsp per quart
- 5% vinegar: 2 tbsp per pint, 4 tbsp per quart

#### Jar Sterilization
Sterilize jars **only when processing is under 10 minutes**:
- Boil 10 minutes at sea level
- Add 1 minute per additional 1000 ft above 1000 ft

#### Cooling & Seal Check
- Cool 12 to 24 hours at room temperature
- Test seals: press center of lid — should not flex
- Unsealed jar: reprocess within 24 hours, refrigerate, or freeze
- **24-hour seal-check reminder** is automatically set when the processing step is finished

#### Rule of Thumb (for foods NOT in USDA tables)
- Only for boiling-water recipes of high-acid kind (jam, jelly, fruit preserve, vinegar pickles)
- Recipe's own sea-level time must be 20 minutes or less
- Add 1 minute per 1000 ft above 1000 ft, rounded UP to next whole 1000 ft
- Labeled: "Rule of thumb, not a published time"
- **Refused for**: longer times, anything in USDA tables, tomatoes, all low-acid foods

### Herbal Preparations

#### Tinctures
- Dried herb: 1:5 (herb weight : alcohol volume)
- Fresh herb: 1:2
- Alcohol type: typically vodka (40-50% ABV)

#### Oxymels
- Honey : vinegar = 1:1 (volume : volume)
- Herb infused into the mixture

#### Glycerites
- Herb : glycerin : water = 1 : 1 : 4 (weight : volume : volume)
- Alcohol-free alternative to tinctures

#### Infused Oils
- Herb : oil = 1:1 (weight : volume)
- For culinary or topical use

#### Salves
- Infused oil : beeswax = 4:1 (volume : weight)
- Plus 5% essential oils by volume of oil

#### Maceration Countdown
- Default: 14 days from start date
- Daily shake reminders at days 3, 7, 10
- Strain date = end date
- Reminders sent via existing notice system with link

### Fermentation

#### Lacto-Fermentation Brine Calculator
- Salt weight = percentage of water weight (or water + vegetable weight)
- **Low**: 1.5% | **Medium**: 2.5% | **High**: 5%
- **Test**: 1000 g water at 2.5% = 25 g salt (0.88 oz)
- Results in grams, ounces, and cups
- Method named in output: "water_only" or "vegetable_plus_water"

### Dehydration

| Food Type | Temperature Range | Typical Time |
|-----------|------------------|--------------|
| Herbs | 95-115°F | 4 hours |
| Fruits | 125-135°F | 8 hours |
| Vegetables | 125-135°F | 6 hours |
| Meats | 145-155°F | 12 hours |

Condition until brittle or leathery. Store in airtight containers.

### Root Cellar / Curing

| Crop | Temperature | Humidity | Storage Time |
|------|-------------|----------|--------------|
| Potatoes | 31-40°F | 85-95% | 180 days |
| Carrots | 32-40°F | 90-95% | 150 days |
| Cabbage | 32-40°F | 90-95% | 180 days |
| Onions | 32-50°F | 65-70% | 180 days |
| Garlic | 32-40°F | 60-70% | 180 days |
| Apples | 30-36°F | 90-95% | 210 days |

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
- **Glycerite Ratio**: Herb:glycerin:water 1:1:4
- **Infused Oil Ratio**: Herb:oil 1:1
- **Salve Ratio**: Oil:beeswax 4:1 + 5% essential oils
- **Maceration Countdown**: Start date, days, shake reminders, strain date

#### Fermentation & Storage
- **Brine Calculator**: Lacto-fermentation salt amounts
- **Dehydration Guide**: Temperature and time by food type
- **Root Cellar Guide**: Curing conditions by crop

#### Supplies
- **Preservation Supplies**: Categorized list (Jars & lids, Acid & safety, Freezer, etc.) with checkboxes to add to family shopping list

---

## API Endpoints

All endpoints require authentication via the Gateway (Bearer token). The Gateway forwards `X-User-Id`, `X-User-Role`, `X-Is-Admin`, `X-Family-Manage` headers.

### Canning
```
POST /api/garden/preservation/canning/altitude-adjusted
  { food, method, altitude_ft, base_processing_min }
  → { method, food, altitude_ft, base_processing_min, adjusted_processing_min, acidification_needed, acid_type, acid_amount }

POST /api/garden/preservation/canning/acidification
  { food, batch_volume_quarts, acidity_class }
  → { acidification_needed, acid_type, acid_amount, ... }

POST /api/garden/preservation/canning/checklist
  { method, food, altitude_ft, base_processing_min }
  → { method, food, altitude_ft, steps[], seal_check_date }
```

### Herbal Preparations
```
POST /api/garden/preservation/tincture      { herb, herb_form, herb_weight_oz, alcohol_type? }
POST /api/garden/preservation/oxymel        { herb, honey_fl_oz }
POST /api/garden/preservation/glycerite     { herb, herb_weight_oz }
POST /api/garden/preservation/infused-oil   { herb, herb_weight_oz }
POST /api/garden/preservation/salve         { oil_fl_oz }
POST /api/garden/preservation/maceration    { start_date?, days? }
```

### Fermentation & Storage
```
POST /api/garden/preservation/brine         { vegetable, vegetable_weight_lbs, brine_strength? }
POST /api/garden/preservation/dehydration   { food_type }
POST /api/garden/preservation/root-cellar   { crop }
```

### Supplies
```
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
- Every cell of every USDA table above
- Each band boundary (1000/1001, 3000/3001, 6000/6001, 2000/2001, 8000/8001)
- Every refusal (unknown food, low-acid for water-bath, altitude out of range, invalid jar)
- Brine and ratio numbers
- Checklist uses adjusted time, correct method, headspace, timers, 24h seal check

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
- Brine calculator works with test case (1000g water, 2.5% = 25g salt)
- Supplies can be added to shopping list

---

## Files

### Backend (Python)
- `services/garden/preservation_tools.py` — All calculator logic
- `services/garden/preservation_combos.json` — USDA/NCHFP data tables (source URL beside each entry)
- `services/garden/main.py` — FastAPI endpoints at `/preservation/*`
- `tests/unit/test_preservation_tools.py` — 76 unit tests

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
- [ ] Rule of thumb calculator for high-acid recipes not in tables
- [ ] Batch size calculator from harvest forecast
- [ ] Integration with pantry goals (auto-suggest preservation methods)
- [ ] Printable checklist PDF export
- [ ] Voice-guided checklist via Jarvis