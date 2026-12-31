# Food Preservation Guide

The **Preserve** tab of the Garden page has five tools: canning, fermentation, drying, tinctures and oils,
and a shopping list for supplies. Every canning time and pressure is a published value from the USDA Complete
Guide to Home Canning and the National Center for Home Food Preservation (NCHFP,
<https://nchfp.uga.edu/how/can>). A combination that is not in the tables is refused with the reason. The one
exception is the clearly labelled estimate below.

## Canning

The screen asks for a food, the height above sea level, the jar and the gauge, and answers with the minutes,
the pressure, the headspace and the source. Under the answer are steps to tick off, with timer buttons.

### Height above sea level

The height changes the time or the pressure, so it is never guessed. It is kept in the garden profile
(`altitude_ft`). Until someone fills it in, the tool offers a suggestion from the weather location, rounded up
to the next 100 ft, and the checklist is refused without a height.

- Boiling water: 0-1000, 1001-3000, 3001-6000 and 6001+ ft. The time changes.
- Pressure, dial gauge: 0-2000, 2001-4000, 4001-6000 and 6001-8000 ft. The pressure changes, not the time.
- Pressure, weighted gauge: 0-1000 and 1001+ ft.

### Boiling water foods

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

### Pressure foods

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

### Acid for tomatoes and figs

Required for all tomato items and figs in water-bath canning:
- Bottled lemon or lime juice: 1 tbsp per pint, 2 tbsp per quart
- Citric acid: 1/4 tsp per pint, 1/2 tsp per quart
- 5% vinegar: 2 tbsp per pint, 4 tbsp per quart

The acid goes into the jar before the food.

### Steps and timers

- Opening the steps starts nothing. Each timed step has its own button, and the server looks the minutes up
  again instead of trusting the browser.
- A pressure canner is vented for 10 minutes before the weight goes on. The timer starts when the pressure is
  reached, and the canner cools by itself.
- Jars are sterilized only when the processing time is under 10 minutes.
- Jars cool for 12 to 24 hours. A reminder to check the seals can be set for 24 hours later.
- A timer that could not be set says so, with the minutes to set by hand.

### Estimate for recipes that are not in the tables

Only for high-acid boiling-water recipes (jam, jelly, fruit preserves, vinegar pickles) with a sea-level time
of 20 minutes or less: 1 extra minute per 1000 ft above 1000 ft, rounded up. It is labelled as a rule of thumb,
not a published time. Tomatoes, low-acid foods, longer times and everything in the tables are refused.

## Fermentation

- **Sauerkraut:** 3 tablespoons of canning salt per 5 lb of cabbage, about 2.25-2.5% of its weight
  (<https://nchfp.uga.edu/how/ferment/recipes/sauerkraut/>).
- **Dill pickles:** per 4 lb of pickling cucumbers, 1/2 cup salt, 1/4 cup vinegar (5%) and 8 cups water
  (<https://nchfp.uga.edu/how/ferment/recipes/dill-pickles/>).

## Drying

| Food Type | Temperature Range | Typical Time | Source |
|-----------|------------------|--------------|--------|
| Herbs | 95-115°F (up to 125°F in humid areas) | 1-4 hours | NCHFP "Drying Herbs" (https://nchfp.uga.edu/how/dry/recipes/herbs/) |
| Fruits | **Follow NCHFP page** - varies by specific food | Varies | NCHFP "Drying Fruits and Vegetables" (https://nchfp.uga.edu/how/dry/drying-general/drying-fruits-and-vegetables/) |
| Vegetables | **Follow NCHFP page** - varies by specific food | Varies | NCHFP "Drying Fruits and Vegetables" (https://nchfp.uga.edu/how/dry/drying-general/drying-fruits-and-vegetables/) |
| **Meat (beef, venison, etc.)** | **140°F** (dryer temp) | **10-24 hours** (less if heated in marinade; first check after 3 hrs) | **NCHFP "Making Jerky" (https://nchfp.uga.edu/how/dry/recipes/jerky/); USDA FSIS "Jerky and Food Safety"** |
| **Poultry** | **140°F** (dryer temp) | **10-24 hours** (less if heated in marinade; first check after 3 hrs) | **NCHFP "Making Jerky" (https://nchfp.uga.edu/how/dry/recipes/jerky/); USDA FSIS "Jerky and Food Safety" (poultry 165°F internal)** |

### Jerky

**Meat:** Heat strips in marinade before drying, OR heat in 275°F oven for 10 minutes after drying (strips up to 1/4 inch) to 160°F internal (USDA FSIS "Jerky and Food Safety"; NCHFP "Making Jerky"). Then dry at 140°F.
**Poultry:** Heat to 165°F internal temperature BEFORE dehydrating (USDA FSIS "Jerky and Food Safety"). Then dry at 140°F.

## Tinctures and oils

| Preparation | Dried herb | Fresh herb |
|-------------|------------|------------|
| Tincture | 1 oz to 5 fl oz alcohol | 1 oz to 2 fl oz alcohol |
| Glycerite | 1 oz to 5 fl oz liquid, 75% glycerin and 25% water | 1 oz to 2 fl oz glycerin |
| Infused oil, for the skin only | 1 oz to 5 fl oz oil | Not offered: water in oil lets germs grow |

An oxymel is equal parts honey and vinegar. A salve is 4 parts infused oil to 1 part beeswax. A reminder to
strain the jar can be set for 2, 4 or 6 weeks.

## Planning helpers

- **Jars needed for a harvest weight:** pounds of a supported food to the number of pint or quart jars, using
  USDA Complete Guide / NCHFP quantity estimates. Unknown foods are refused (no guess).
- **Shelf-life dates:** the catalog quality window for a preservation method, plus an optional packed-date
  `use_by` date (calendar-month math). Quality guideline, not a safety guarantee.
- **Blanching guide and timer:** NCHFP blanching time, prep, and cool-in-ice-water note for freezing a
  vegetable. The timer uses the looked-up minutes (never a browser-supplied time). Vegetables that do not
  need blanching (for example tomatoes for freezing) return 0 minutes and no timer.

## Shopping list

Jars, lids, acid and other supplies, by kind. Tap what is missing and add it to the family shopping list.

## API

Everything is under `/api/garden/preservation` and needs a signed-in person. Refusals are 422 with the reason.

| Endpoint | What it does |
|----------|--------------|
| `GET /altitude` | `altitude_ft` from the profile, or `suggested_ft` |
| `POST /canning/altitude-adjusted` | Time, pressure and headspace for one food |
| `POST /canning/checklist` | The same with the steps |
| `POST /canning/checklist/start-timer` | Starts the timer of one step |
| `POST /canning/seal-check` | Reminder in 24 hours to check the seals |
| `POST /canning/acidification` | Acid for a batch of jars |
| `POST /canning/rule-of-thumb` | The labelled estimate |
| `POST /tincture`, `/oxymel`, `/glycerite`, `/infused-oil`, `/salve` | Amounts for one preparation |
| `POST /strain-reminder` | Reminder when a jar is ready to strain |
| `POST /brine` | Salt, vinegar and water |
| `POST /dehydration` | Temperature, time and doneness |
| `POST /shelf-life` | Quality window and optional packed-date use-by date |
| `POST /jars-needed` | Jars needed for a harvest weight (USDA yield estimate) |
| `POST /blanching` | Blanching time and prep for freezing a vegetable |
| `POST /blanching/start-timer` | Starts the looked-up blanching timer |
| `GET /supplies` | Supplies by kind |

## Code

- `services/garden/preservation_tools.py`: the rules; `preservation_combos.json`: the tables with their sources
- `services/ui/src/components/garden/preserving/`: the screens
- `tests/unit/test_preservation_tools.py`, `services/garden/tests/test_canning_routes.py`,
  `services/garden/tests/test_preservation_planning_tools.py` and `services/ui/e2e/layout/garden.spec.ts`: the tests
