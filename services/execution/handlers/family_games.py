"""
Family games over Talk.

A small, dependency-free game kit the Jarvis bot can run inside a conversation:
trivia and memory. Games are pure state machines so they can be unit tested
without a bot, a room, or a model.

Scoring is deliberately gentle: every correct answer is worth a star from a
small bank, so a kid playing badly still scores. A parent's job is to make the
other kids laugh, not to end up on a scoreboard.
"""

from __future__ import annotations

import os
import random
import re
import time
from dataclasses import dataclass, field
from typing import Any

FENCE = "```jarvis-envelope"

CARD_KINDS = ("game",)

# Trivia sessions: a room plays a fixed number of questions, easy first, and
# the dial moves with the room - rounds it answers correctly raise it, a round
# that closes without a correct answer lowers it. A round also expires so one
# quiet player cannot stall the whole session.
SESSION_LENGTH = 10
TRIVIA_ROUND_SECONDS = 120
# How long after a new question an answer to the one before it is still taken
# as late, not as a guess: players see the next question seconds apart, and a
# kid typing the last answer should not lose their turn on the new one.
TRIVIA_LATE_ANSWER_SECONDS = 20

# Kept small and warm on purpose: gentle content, no trick questions, and
# enough local colour to play at home. Extend by adding entries.
TRIVIA_QUESTIONS: list[dict[str, Any]] = [
    {
        "question": "What is the capital of Arizona?",
        "answers": ["Phoenix", "phoenix"],
        "hint": "It is named after a bird that rises from ashes.",
        "difficulty": 1,
    },
    {
        "question": "How many days are in a leap year?",
        "answers": ["366", "three hundred sixty six"],
        "hint": "One more than a normal year.",
        "difficulty": 1,
    },
    {
        "question": "What do you call a baby dog?",
        "answers": ["puppy", "pup", "a puppy"],
        "hint": "It rhymes with 'cuppy'.",
        "difficulty": 1,
    },
    {
        "question": "Which planet is known as the Red Planet?",
        "answers": ["mars", "Mars"],
        "hint": "Named after the god of war.",
        "difficulty": 1,
    },
    {
        "question": "What colour do you get when you mix blue and yellow?",
        "answers": ["green", "Green"],
        "hint": "The colour of grass.",
        "difficulty": 1,
    },
    {
        "question": "How many minutes are in an hour?",
        "answers": ["60", "sixty"],
        "hint": "The same number of seconds in a minute.",
        "difficulty": 1,
    },
    {
        "question": "What is the first book of the Bible?",
        "answers": ["Genesis", "genesis"],
        "hint": "It means 'origin'.",
        "difficulty": 1,
    },
    {
        "question": "Which ocean is the largest?",
        "answers": ["pacific", "the pacific", "Pacific Ocean", "the pacific ocean"],
        "hint": "It is the biggest of the five.",
        "difficulty": 1,
    },
    {
        "question": "How many sides does a hexagon have?",
        "answers": ["6", "six"],
        "hint": "The name says it: hex = six.",
        "difficulty": 1,
    },
    {
        "question": "What is the freezing point of water in Celsius?",
        "answers": ["0", "zero", "0 degrees", "0 c"],
        "hint": "It is the number at the bottom of a thermometer.",
        "difficulty": 1,
    },
    {
        "question": "How many continents are there on Earth?",
        "answers": ["7", "seven"],
        "hint": "One for each colour of the rainbow.",
        "difficulty": 2,
    },
    {
        "question": "What do bees make?",
        "answers": ["honey"],
        "hint": "It goes in tea.",
        "difficulty": 2,
    },
    {
        "question": "Which month gets an extra day in a leap year?",
        "answers": ["february", "feb"],
        "hint": "The shortest month.",
        "difficulty": 2,
    },
    {
        "question": "What is the largest planet in our solar system?",
        "answers": ["jupiter"],
        "hint": "It has a giant red spot.",
        "difficulty": 2,
    },
    {
        "question": "How many legs does a spider have?",
        "answers": ["8", "eight"],
        "hint": "Two fewer than ten.",
        "difficulty": 2,
    },
    {
        "question": "Which animal is called the King of the Jungle?",
        "answers": ["lion", "the lion"],
        "hint": "He has a big mane.",
        "difficulty": 2,
    },
    {
        "question": "What do you call ice pellets that fall from clouds?",
        "answers": ["hail", "hailstones"],
        "hint": "Not snow, not rain.",
        "difficulty": 2,
    },
    {
        "question": "What is the capital of France?",
        "answers": ["paris"],
        "hint": "The Eiffel Tower lives there.",
        "difficulty": 3,
    },
    {
        "question": "How many players from one team are on the field in a soccer game?",
        "answers": ["11", "eleven"],
        "hint": "One goalkeeper plus ten.",
        "difficulty": 3,
    },
    {
        "question": "Who painted the Mona Lisa?",
        "answers": ["leonardo da vinci", "da vinci", "leonardo"],
        "hint": "He was also an inventor.",
        "difficulty": 3,
    },
    {
        "question": "What is the hardest natural substance?",
        "answers": ["diamond"],
        "hint": "It sparkles on rings.",
        "difficulty": 3,
    },
    {
        "question": "What is the longest river in Africa?",
        "answers": ["the nile", "nile"],
        "hint": "It flows through Egypt.",
        "difficulty": 3,
    },
]

BIBLE_TRIVIA_QUESTIONS: list[dict[str, Any]] = [
    {
        "question": "Who built the ark?",
        "answers": ["Noah", "noah"],
        "hint": "He also sent out a dove.",
        "difficulty": 1,
    },
    {
        "question": "What sea did Moses lead the Israelites across?",
        "answers": ["Red Sea", "the red sea", "red"],
        "hint": "Its name is a colour.",
        "difficulty": 1,
    },
    {
        "question": "How many disciples did Jesus choose?",
        "answers": ["12", "twelve"],
        "hint": "The same number as the tribes of Israel.",
        "difficulty": 2,
    },
    {
        "question": "What is the first book of the New Testament?",
        "answers": ["Matthew", "matthew"],
        "hint": "It opens with a genealogy of Jesus.",
        "difficulty": 2,
    },
    {
        "question": "Who was swallowed by a great fish?",
        "answers": ["Jonah", "jonah"],
        "hint": "He ran from Nineveh.",
        "difficulty": 1,
    },
    {
        "question": "In which town was Jesus born?",
        "answers": ["Bethlehem", "bethlehem"],
        "hint": "The city of David.",
        "difficulty": 1,
    },
    {
        "question": "Which disciple betrayed Jesus?",
        "answers": ["Judas", "judas", "Judas Iscariot"],
        "hint": "His surname was Iscariot.",
        "difficulty": 1,
    },
    {
        "question": "What did David use to face Goliath?",
        "answers": ["sling", "a sling", "sling and stone", "sling and a stone", "stone"],
        "hint": "A shepherd's weapon.",
        "difficulty": 1,
    },
    {
        "question": "What is the longest book of the Bible?",
        "answers": ["Psalms", "psalms", "Psalm"],
        "hint": "It is a book of songs and prayers.",
        "difficulty": 2,
    },
    {
        "question": "Who was the first man?",
        "answers": ["Adam", "adam"],
        "hint": "Eve was made from his rib.",
        "difficulty": 1,
    },
    {
        "question": "Who was thrown into the lions' den?",
        "answers": ["Daniel", "daniel"],
        "hint": "He kept praying even when it was against the law.",
        "difficulty": 2,
    },
    {
        "question": "Who led the Israelites out of Egypt?",
        "answers": ["Moses", "moses"],
        "hint": "He talked with God at the burning bush.",
        "difficulty": 2,
    },
    {
        "question": "Who was the first king of Israel?",
        "answers": ["Saul", "saul", "King Saul"],
        "hint": "He came before King David.",
        "difficulty": 2,
    },
    {
        "question": "What did God make on the first day?",
        "answers": ["light"],
        "hint": "Let there be...",
        "difficulty": 2,
    },
    {
        "question": "How many books are in the Bible?",
        "answers": ["66", "sixty six"],
        "hint": "39 in the Old Testament plus 27 in the New.",
        "difficulty": 3,
    },
    {
        "question": "Who wrote many of the letters in the New Testament?",
        "answers": ["Paul", "paul", "the apostle paul", "saint paul"],
        "hint": "He used to be called Saul.",
        "difficulty": 3,
    },
    {
        "question": "What is the shortest verse in the Bible?",
        "answers": ["jesus wept", "jesus cried"],
        "hint": "It is in the book of John.",
        "difficulty": 3,
    },
]

# The starter set above plus the reviewed bank (bible_trivia_bank.py): 17
# questions meant every second ten-question game repeated the last one.
from services.execution.handlers.bible_trivia_bank import bank as _bible_bank  # noqa: E402

BIBLE_TRIVIA_QUESTIONS += [
    q for q in _bible_bank() if q["question"] not in {b["question"] for b in BIBLE_TRIVIA_QUESTIONS}
]

MEMORY_WORDS = [
    "spaceship", "pancake", "rainbow", "treasure", "dinosaur", "moonwalk",
    "cupcake", "volcano", "penguin", "telescope", "blanket", "garden",
]

# Draw & Guess words: concrete, drawable things a child knows, no abstract
# terms that turn into an argument about whether a scribble "counts".
DRAW_WORDS = [
    "ladder", "rocket", "elephant", "spider", "castle", "teapot", "drum",
    "umbrella", "octopus", "dragon", "pumpkin", "lighthouse", "cactus",
    "penguin", "violin", "tractor", "snowman", "kettle", "giraffe",
    "helicopter", "pizza", "backpack", "windmill", "turtle", "waffle",
    "campfire", "parachute", "toaster", "hammock", "jellyfish", "milkshake",
    "scarecrow", "spaceship", "sandwich", "treasure chest", "sloth",
    "bicycle", "candle", "dolphin", "ferris wheel", "mailbox", "robot",
]

# How long one drawing lasts, and how many wrong guesses before an extra
# letter of the word is revealed. Without the second rule one quiet artist can
# leave the room guessing a word they have no way to narrow down.
DRAW_ROUND_SECONDS = 90
DRAW_HINT_EVERY = 3
DRAW_MAX_ROUNDS = 6

# Choose-your-own-adventure stories: bundled, deterministic passage graphs the
# room reads aloud together, so the story never needs a model (or a network)
# mid-game and can never wander off script. A passage has text and a list of
# choices; a choice names where it leads ("goto") and what the room reads when
# it gets there. A passage with no choices is an ending - the story is over
# and the final board is posted. Warm, gentle, Biblical-worldview fare: light,
# shepherds, gardens and second chances, and no passage that frightens a kid
# for longer than it takes to read it.
STORY_ADVENTURES: list[dict[str, Any]] = [
    {
        "title": "The Lantern and the Lost Lamb",
        "start": "dusk",
        "passages": {
            "dusk": {
                "text": (
                    "Supper time on the farm, and Little Star the lamb is nowhere in the pen. The barn "
                    "door hangs open, the wind smells of rain, and the hills are turning blue with dusk. "
                    "What do you do first?"
                ),
                "choices": [
                    {"text": "Take the old lantern from the barn hook and climb the hill", "goto": "lantern"},
                    {"text": "Run to the village and wake the shepherd Eli", "goto": "village"},
                ],
            },
            "lantern": {
                "text": (
                    "The lantern's small flame pushes the dark back a step. Halfway up the hill you hear "
                    "the faintest bleat from behind the rocks."
                ),
                "choices": [
                    {"text": "Climb the rocks toward the bleat", "goto": "rocks"},
                    {"text": "Sing Little Star's favourite hymn so she can find your voice", "goto": "song"},
                ],
            },
            "village": {
                "text": (
                    "Eli pulls on his boots and grabs a rope and a basket. \"Two of us are stronger than "
                    "one.\" At the crossroads he points down two paths."
                ),
                "choices": [
                    {"text": "Follow the stream past the old mill", "goto": "mill"},
                    {"text": "Climb the north ridge where lambs like to nap", "goto": "ridge"},
                ],
            },
            "rocks": {
                "text": (
                    "There in a stony crack is Little Star - frightened, but safe. As you reach for her "
                    "the wind sneezes out the lantern."
                ),
                "choices": [
                    {"text": "Feel your way down, one hand on the little woolly back", "goto": "starlight"},
                    {"text": "Sit down and wait for the moon to rise", "goto": "moonwait"},
                ],
            },
            "song": {
                "text": (
                    "Your song floats up the hillside. The bleating stops - then starts again, closer, "
                    "following your voice the way a duckling follows a shepherd."
                ),
                "choices": [
                    {"text": "Walk toward the sound, past the old oak", "goto": "oak"},
                    {"text": "Stay put and let her come to you", "goto": "homer"},
                ],
            },
            "mill": {
                "text": (
                    "The mill wheel turns slowly in the moonlight. Beside it, nibbling the long grass, is "
                    "not Little Star but a deer family - and a tiny spotted fawn that looks just as lost."
                ),
                "choices": [
                    {"text": "Share your bread with the fawn and win its trust", "goto": "meadow"},
                    {"text": "Leave them be and hurry up the ridge", "goto": "ridge"},
                ],
            },
            "ridge": {
                "text": (
                    "From the top of the ridge you see it: a small white dot under the great oak - and a "
                    "flash of lantern light. Eli is coming up the other path."
                ),
                "choices": [
                    {"text": "Wave your lantern so Eli can see you", "goto": "together"},
                    {"text": "Slide down the ridge to the oak alone", "goto": "oak"},
                ],
            },
            "oak": {
                "text": (
                    "Under the old oak is Little Star, chewing something she must have found. She looks up "
                    "as if nothing happened. Behind the tree a path you have never seen leads toward the "
                    "village lights."
                ),
                "choices": [
                    {"text": "Walk home the new way, with Little Star", "goto": "newway"},
                    {"text": "Climb back over the rocks the way you came", "goto": "longway"},
                ],
            },
            "starlight": {
                "text": (
                    "Step by step you feel your way down, one hand on the little woolly back. When you "
                    "reach the meadow the clouds part and the stars come out, as if the sky itself came to "
                    "help. Little Star bleats once, happy, and you walk home under the biggest sky you "
                    "have ever seen."
                ),
            },
            "moonwait": {
                "text": (
                    "You sit on the cool rock and wait, with Little Star close beside you. Slowly the moon "
                    "rises, round and silver, and fills the crack with light the way water fills a cup. "
                    "You walk home in the moonlight, both of you safe."
                ),
            },
            "homer": {
                "text": (
                    "You wait. Soon two pointed ears pop up over the grass - Little Star has found her own "
                    "way, guided by your song. She trots up as if nothing happened, and you walk home "
                    "under the first stars. Eli finds you at the gate, but the lantern was never needed "
                    "after all. Some nights a song is enough."
                ),
            },
            "meadow": {
                "text": (
                    "The fawn's mother watches from the trees, then nudges a shortcut through the fence - "
                    "to the meadow where the farmer keeps lost lambs. A dozen lambs sleep in the "
                    "haystacks. You leave Little Star with her new friends, your heart full, and decide "
                    "that tomorrow you will check the latch twice."
                ),
            },
            "together": {
                "text": (
                    "You wave the lantern and Eli waves back. He reaches the oak just as Little Star "
                    "lifts her head. Together you walk her home, the three of you - you, Eli, and one "
                    "very surprised lamb - and the supper you missed turns out to be the best kind of "
                    "adventure."
                ),
            },
            "newway": {
                "text": (
                    "The new path winds down through the singing grass, and Little Star skips beside you "
                    "like she has walked it a hundred times. By the time you see the farmhouse lantern "
                    "you have told her the whole story of the night, and she is already dreaming of the "
                    "next one."
                ),
            },
            "longway": {
                "text": (
                    "The way back is longer, but Little Star skips beside you and you tell her the whole "
                    "story of the night by the time the farmhouse lantern shows between the hills. She "
                    "falls asleep to the last word, and you carry the story - and the lamb - home."
                ),
            },
        },
    },
    {
        "title": "The Garden Gate",
        "start": "gate",
        "passages": {
            "gate": {
                "text": (
                    "Saturday morning, and Grandma asks you to water the tomatoes. But the little garden "
                    "gate with the rusty hinge is locked, and you have never seen its key. What do you do?"
                ),
                "choices": [
                    {"text": "Look in the cookie tin where Grandma keeps her treasures", "goto": "tin"},
                    {"text": "Knock on the shed and ask Grandpa for help", "goto": "shed"},
                ],
            },
            "tin": {
                "text": (
                    "Inside the cookie tin (which holds no cookies) is a brass key with a daisy tied to "
                    "it, and a note: \"For the one who waters the garden.\""
                ),
                "choices": [
                    {"text": "Unlock the gate and step into the garden", "goto": "garden"},
                    {"text": "Bring the key to Grandpa first - it might be his", "goto": "shed"},
                ],
            },
            "shed": {
                "text": (
                    "Grandpa wipes his hands on his overalls and smiles. \"That gate opens the garden I "
                    "planted for you. But first, will you help me carry these seedlings?\""
                ),
                "choices": [
                    {"text": "Help Grandpa carry the seedlings, then open the gate together", "goto": "open_together"},
                    {"text": "Take the key and open the gate by yourself", "goto": "garden"},
                ],
            },
            "garden": {
                "text": (
                    "The gate creaks open. Rows of tomatoes wait in the morning sun - and in the middle is "
                    "a small plot with a wooden sign: \"Mia's plot. She visits on Sundays.\" Mia is the new "
                    "kid at school who sits alone at lunch."
                ),
                "choices": [
                    {"text": "Water Mia's plot too, and leave a note: \"See you Sunday\"", "goto": "mia_note"},
                    {"text": "Ask Grandpa who Mia is", "goto": "ask_grandpa"},
                ],
            },
            "ask_grandpa": {
                "text": (
                    "Grandpa kneels beside you in the soil. \"Mia's dad works nights. She waters this "
                    "plot for him on Sundays - it is her job, her pride, and her hello to the garden.\""
                ),
                "choices": [
                    {"text": "Offer to water Mia's plot on Sundays too", "goto": "share_sundays"},
                    {"text": "Ask Grandpa about the first seed he ever planted", "goto": "first_seed"},
                ],
            },
            "first_seed": {
                "text": (
                    "\"I was your size,\" he says, \"and I planted a bean in a tin can. It died. I planted "
                    "another. It died too. The third one...\""
                ),
                "choices": [
                    {"text": "Ask what happened the third time", "goto": "keep_going"},
                    {"text": "Ask to plant a bean of your own this year", "goto": "plant_bean"},
                ],
            },
            "open_together": {
                "text": (
                    "You carry the seedlings two at a time while Grandpa holds the gate. Together you "
                    "plant the row, water it, and hang your own little sign on the fence: \"Watered by "
                    "both of us.\" Grandma finds you at supper with soil on your knees and calls it the "
                    "best morning's work the garden has ever had."
                ),
            },
            "mia_note": {
                "text": (
                    "You water Mia's plot slowly, like a secret, and tuck the note between the stakes. "
                    "On Sunday you are both there at the same time - two gardeners with a promise - and "
                    "Mia saves you a tomato the size of your fist."
                ),
            },
            "share_sundays": {
                "text": (
                    "\"Two gardeners are better than one,\" says Grandpa, which is exactly what the "
                    "shepherd Eli said on the hill that time. From then on Sunday mornings belong to you "
                    "and Mia and the little gate with the rusty hinge, which stops being rusty because "
                    "you oil it every week."
                ),
            },
            "keep_going": {
                "text": (
                    "\"The third one grew so high I could not see the top of it,\" Grandpa says. \"Keeping "
                    "going is the whole secret. Seeds, stars, friends - everything good takes a second "
                    "try.\" You decide that this summer you will be the kind of gardener who keeps going."
                ),
            },
            "plant_bean": {
                "text": (
                    "Grandpa digs a small hole for you and shows you how deep a bean likes to be tucked "
                    "in. You pat the soil down twice. \"Now we wait together,\" he says, and for the rest "
                    "of the morning the two of you check on the tin can from the year he was your size, "
                    "just in case."
                ),
            },
        },
    },
    {
        "title": "The Kite on the Elm",
        "start": "hill",
        "passages": {
            "hill": {
                "text": (
                    "A blustery Saturday, and your new kite Skyhopper catches the wind - then tangles "
                    "itself in the great elm at the top of the hill. Its string is wound around a branch, "
                    "high above the ground. What do you do?"
                ),
                "choices": [
                    {"text": "Climb the elm yourself", "goto": "climb"},
                    {"text": "Run home for the ladder and get Dad", "goto": "dad"},
                ],
            },
            "climb": {
                "text": (
                    "Three branches up, the bark scratches your hands, and there is Skyhopper - right "
                    "there. But so is a bird's nest with three eggs in it, and the mother bird is "
                    "circling you, chirping warnings."
                ),
                "choices": [
                    {"text": "Carefully reach past the nest for the kite", "goto": "nest"},
                    {"text": "Climb down and leave the nest alone", "goto": "careful_down"},
                ],
            },
            "careful_down": {
                "text": (
                    "You climb down one careful step at a time. At the bottom you see the kite's string "
                    "swaying - and your friend Mia, walking her dog, saw the whole thing."
                ),
                "choices": [
                    {"text": "Ask Mia to hold the ladder while you fetch it from the shed", "goto": "mia_ladder"},
                    {"text": "Shake the trunk and see if the wind will free the kite", "goto": "shake"},
                ],
            },
            "dad": {
                "text": (
                    "Dad carries the ladder, but after the rain the ground is soft. Your neighbour Mia "
                    "offers to stand by and steady the ladder's feet."
                ),
                "choices": [
                    {"text": "Let Mia steady the ladder while Dad climbs", "goto": "mia_steady"},
                    {"text": "Wait for a calm moment when the wind dies, then shake the tree", "goto": "shake"},
                ],
            },
            "shake": {
                "text": (
                    "You push and shake the trunk until your arms ache. The kite wobbles, slides... and "
                    "tangles deeper. Sometimes the gentle way is also the smarter way."
                ),
                "choices": [
                    {"text": "Admit it and go get the ladder with Dad", "goto": "dad"},
                    {"text": "Let the kite rest in the tree until calmer weather", "goto": "rest"},
                ],
            },
            "nest": {
                "text": (
                    "The mother bird dives and nudges your hat, and you hold very still. From this close "
                    "the eggs are speckled like the pictures in your book. You whisper \"sorry\" to her "
                    "and climb down carefully: the kite can wait, the eggs cannot. Skyhopper will spend "
                    "the night in the elm, and you will spend it planning a better day to bring the ladder."
                ),
            },
            "mia_ladder": {
                "text": (
                    "Mia holds the ladder steady the way only a friend who saw the whole thing can. You "
                    "climb up and unwind the string one loop at a time while she counts down from the "
                    "ground. \"Three more loops... two...\" The kite pops free - into your hands, not "
                    "the grass. Skyhopper flies again that afternoon, higher than ever, and you learned "
                    "two things: never climb past a nest, and always ask a friend to hold the ladder."
                ),
            },
            "mia_steady": {
                "text": (
                    "Mia plants her feet at the ladder's base. \"I've got you,\" she says, the way you "
                    "say a thing you mean. Dad frees the kite on the first try. Skyhopper rises above the "
                    "elm, above the church steeple, above the rooftops - so high it looks like a star "
                    "that got loose. Mia says it looks like the star over Bethlehem. You agree: some "
                    "kites are just stars with string."
                ),
            },
            "rest": {
                "text": (
                    "You leave Skyhopper in the elm like a bird's neighbour, and the two of you go home "
                    "to hot cocoa. Some things are better waited for. The wind will calm, the ladder will "
                    "come, and the kite will not mind the view - it has the best seat on the hill."
                ),
            },
        },
    },
]


def normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", str(text or "").lower()).strip()


# Words an answer may add or drop without changing it: "the Red Sea" is "Red
# Sea", "King Saul" is "Saul", "Mount Ararat" is "Ararat".
_FILLER_WORDS = frozenset({
    "a", "an", "the", "of", "and", "to", "in", "on", "it", "was", "is", "its", "he", "she",
    "king", "queen", "saint", "st", "apostle", "prophet", "mount", "mt", "book", "city",
})


def _answer_words(text: str) -> list[str]:
    """Content words, singular: "Psalm" and "Psalms" are one answer."""
    words = [w for w in normalize(text).split() if w not in _FILLER_WORDS]
    return [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words]


def _edit_distance(a: str, b: str) -> int:
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def _same_word(given: str, wanted: str) -> bool:
    """Equal, or one slip in a long name ("Zaccheus", "Gethsemene"). Short
    names stay exact so that Judah never passes for Judas or Saul for Paul."""
    if given == wanted:
        return True
    if len(wanted) >= 10:
        return _edit_distance(given, wanted) <= 2
    if len(wanted) >= 6:
        return _edit_distance(given, wanted) <= 1
    return False


def is_correct(answer: str, accepted: list[str]) -> bool:
    """Every content word of one accepted answer appears in the reply.

    "it was Moses" and "the red sea" count; a fragment does not -- "Jesus" is
    not "Jesus wept", and "the" alone matches nothing. Short forms a kid may
    give ("red") are listed as accepted answers of their own.
    """
    given = _answer_words(answer)
    if not given:
        return False
    for option in accepted:
        wanted = _answer_words(option)
        if wanted and all(any(_same_word(g, w) for g in given) for w in wanted):
            return True
    return False


@dataclass
class Player:
    name: str
    stars: int = 0
    correct: int = 0
    attempts: int = 0


@dataclass
class GameState:
    """One running game in one room."""

    kind: str
    token: str
    question: str = ""
    answers: list[str] = field(default_factory=list)
    revealed: list[str] = field(default_factory=list)
    board: list[str] = field(default_factory=list)
    players: dict[str, Player] = field(default_factory=dict)
    round: int = 0
    started_at: float = field(default_factory=time.time)
    over: bool = False

    # Trivia session state (empty for memory games). `served` lists the text of
    # every question already asked this session; `dial` is the current
    # difficulty (it steps up every three correct answers); `roster` maps
    # normalized aliases to a canonical key and `roster_names` back to a
    # display name (empty roster = an open room).
    pool: list[dict[str, Any]] = field(default_factory=list)
    served: list[str] = field(default_factory=list)

    # Draw & guess state: the session's words (one per round, drawn in order),
    # the secret word, who is drawing it (canonical key), the rotation of
    # drawers for a multi-round session, and how many wrong guesses have come
    # in for the current word (they unlock hints).
    words: list[str] = field(default_factory=list)
    secret: str = ""
    drawer: str = ""
    drawers: list[str] = field(default_factory=list)
    wrong_guesses: int = 0
    hints_shown: int = 0
    draw_started_at: float = 0.0
    dial: int = 1
    session_len: int = 0
    question_number: int = 0
    roster: dict[str, str] = field(default_factory=dict)
    roster_names: dict[str, str] = field(default_factory=dict)
    answered: set[str] = field(default_factory=set)
    last_correct: bool | None = None
    correct_count: int = 0
    question_started_at: float = 0.0
    previous_answers: list[str] = field(default_factory=list)

    # Story adventure state: the branching story being read aloud (a bundled
    # passage graph) and the id of the passage the room is currently on.
    story: dict[str, Any] | None = None
    passage: str = ""

    def player(self, name: str) -> Player:
        key = normalize(name) or "anon"
        if key not in self.players:
            self.players[key] = Player(name=str(name or "anon").strip() or "anon")
        return self.players[key]

    def canonical(self, who: str) -> str | None:
        """Map a speaker to their session key. None = not in the roster.

        Without a roster (a direct or hand-started game) anyone who answers
        joins the game, which is how the unit tests drive single questions.
        """
        if not self.roster:
            return normalize(who) or "anon"
        key = normalize(who)
        if key in self.roster:
            return self.roster[key]
        return None

    def session_player(self, key: str, fallback: str = "") -> Player:
        name = self.roster_names.get(key) or str(fallback or "").strip() or key
        if key not in self.players:
            self.players[key] = Player(name=name)
        return self.players[key]

    @property
    def roster_keys(self) -> set[str]:
        return set(self.roster.values())

    @property
    def leaderboard(self) -> list[Player]:
        return sorted(self.players.values(), key=lambda p: (-p.stars, -p.correct, p.name))


def draw_trivia_question(state: GameState) -> None:
    """Ask the next unserved question nearest the current difficulty dial."""
    remaining = [q for q in state.pool if q["question"] not in state.served]
    if not remaining:
        return
    near: list[dict[str, Any]] = []
    for distance in range(4):
        tiers = {state.dial - distance, state.dial + distance}
        near = [q for q in remaining if int(q.get("difficulty", 1)) in tiers]
        if near:
            break
    picked = random.choice(near)  # game content, not security
    state.previous_answers = list(state.answers)
    state.question = picked["question"]
    state.answers = list(picked["answers"])
    state.served.append(picked["question"])
    state.question_number = len(state.served)
    state.answered = set()
    state.last_correct = None
    state.question_started_at = time.time()


def advance_trivia(state: GameState) -> dict[str, Any]:
    """Close the current question: move the dial, then ask the next one.

    Returns ``{"finished": True, ...}`` after the last question instead.
    """
    # The dial follows overall performance: every three correct answers the
    # room moves up a level; missed questions never push it back down, so a
    # struggling kid never sees the game slide away from them.
    state.dial = min(3, 1 + state.correct_count // 3)
    if len(state.served) >= state.session_len:
        state.over = True
        state.question = ""
        state.answers = []
        return {
            "finished": True,
            "leaderboard": [(p.name, p.stars) for p in state.leaderboard],
        }
    draw_trivia_question(state)
    return {
        "finished": False,
        "question": state.question,
        "number": state.question_number,
        "leaderboard": [(p.name, p.stars) for p in state.leaderboard],
    }


class GameRegistry:
    """In-memory games keyed by room token. One game per room at a time."""

    def __init__(self) -> None:
        self._games: dict[str, GameState] = {}

    def get(self, token: str) -> GameState | None:
        return self._games.get(token)

    def start_trivia(
        self,
        token: str,
        question: dict[str, Any] | None = None,
        questions: list[dict[str, Any]] | None = None,
        roster: dict[str, str] | None = None,
        roster_names: dict[str, str] | None = None,
        session_length: int | None = None,
    ) -> GameState:
        """Start a session. `roster` locks the players - only aliases listed in
        it (normalized alias -> canonical key) can answer. Without a roster the
        room stays open and anyone who answers joins, which direct unit tests
        and hand-started games use."""
        pool = list(questions or TRIVIA_QUESTIONS)
        state = GameState(
            kind="trivia",
            token=token,
            pool=pool,
            roster=dict(roster or {}),
            roster_names=dict(roster_names or {}),
            session_len=min(session_length or SESSION_LENGTH, len(pool)),
        )
        if question is not None:
            # A single focused question (legacy start and unit tests).
            state.question = question["question"]
            state.answers = list(question["answers"])
            state.served = [state.question]
            state.question_number = 1
            state.session_len = 1
            state.question_started_at = time.time()
        else:
            draw_trivia_question(state)
        self._games[token] = state
        return state

    def start_memory(self, token: str, pairs: int = 4) -> GameState:
        count = max(2, min(int(pairs), 6))
        # Pick the words first, then duplicate them: sampling 2n distinct words
        # would produce a deck with no pairs at all.
        chosen = random.sample(MEMORY_WORDS, count)
        board = chosen + chosen
        random.shuffle(board)
        state = GameState(
            kind="memory",
            token=token,
            board=board,
            # Every card starts face down. A first card shown face up could
            # never be matched (a flip takes two face-down cards), so the game
            # could not finish.
            revealed=[],
        )
        self._games[token] = state
        return state

    def start_draw(
        self,
        token: str,
        roster: dict[str, str] | None = None,
        roster_names: dict[str, str] | None = None,
        rounds: int | None = None,
        word: str | None = None,
        starter: str | None = None,
    ) -> GameState:
        """Start a Draw & Guess session: one drawing per round, the drawer
        rotating through the roster in order. `starter` draws first; `word`
        pins the first secret (unit tests). Without a roster the room stays
        open and the starter draws every round."""
        total = max(1, min(int(rounds or DRAW_MAX_ROUNDS), DRAW_MAX_ROUNDS))
        words = [word] if word else []
        filler = random.sample([w for w in DRAW_WORDS if w not in words], total - len(words))
        words = (words + filler)[:total]
        rotation: list[str] = []
        for key in (roster or {}).values():
            if key not in rotation:
                rotation.append(key)
        starter_key = ""
        if starter:
            starter_key = (roster or {}).get(normalize(starter)) or normalize(starter) or "anon"
            if starter_key in rotation:
                # Whoever started the game draws first, then the rotation.
                rotation.remove(starter_key)
                rotation.insert(0, starter_key)
        if not rotation:
            rotation = [starter_key or "anon"]
        state = GameState(
            kind="draw",
            token=token,
            roster=dict(roster or {}),
            roster_names=dict(roster_names or {}),
            words=words,
            drawers=rotation,
            secret=words[0],
            drawer=rotation[0],
            round=1,
            session_len=len(words),
            draw_started_at=time.time(),
        )
        if starter:
            state.session_player(starter_key or "anon", fallback=starter)
        self._games[token] = state
        return state

    def start_story(
        self,
        token: str,
        story: dict[str, Any] | None = None,
        roster: dict[str, str] | None = None,
        roster_names: dict[str, str] | None = None,
    ) -> GameState:
        """Start a choose-your-own-adventure session. `story` pins the adventure
        (unit tests); without one the room gets a random bundled story. Without
        a roster the room stays open and anyone who picks joins."""
        adventure = story or random.choice(STORY_ADVENTURES)
        passages = adventure.get("passages") or {}
        start = str(adventure.get("start") or "")
        state = GameState(
            kind="story",
            token=token,
            story=adventure,
            passage=start if start in passages else next(iter(passages), ""),
            roster=dict(roster or {}),
            roster_names=dict(roster_names or {}),
        )
        self._games[token] = state
        return state

    def drop(self, token: str) -> None:
        self._games.pop(token, None)

    def reset(self) -> None:
        self._games.clear()


registry = GameRegistry()


def trivia_prompt(state: GameState, hint: bool = False) -> str:
    if state.session_len > 1 and state.question_number:
        title = f"🧠 Trivia - question {state.question_number} of {state.session_len}"
    else:
        title = "🧠 Trivia time"
    lines = [title, state.question]
    if hint:
        hint_text = next(
            (
                q["hint"]
                for q in (*TRIVIA_QUESTIONS, *BIBLE_TRIVIA_QUESTIONS)
                if q["question"] == state.question
            ),
            "think!",
        )
        lines.append(f"(hint: {hint_text})")
    lines.append("Reply with your answer. Everyone plays at once.")
    return "\n".join(lines)


def _memory_board_line(state: GameState) -> str:
    """The board as the room sees it: the word where a card is face up, its
    number where it is still hidden. Without this a player cannot know which
    card to turn, which is what made the game unplayable in chat."""
    return "  ".join(
        f"{i + 1}:{word}" if i in state.revealed else f"{i + 1}:?"
        for i, word in enumerate(state.board)
    )


def memory_board_lines(state: GameState) -> list[str]:
    """The board as the room sees it: a face-down card shows its number, a
    card that is up shows its word. Without the numbers there is no way to say
    which card to flip - which is the whole game."""
    cells = [
        f"{i + 1}. {word}" if i in state.revealed else f"{i + 1}. ?"
        for i, word in enumerate(state.board)
    ]
    return ["   ".join(cells[i : i + 4]) for i in range(0, len(cells), 4)]


def memory_prompt(state: GameState) -> str:
    face_down = len(state.board) - len(state.revealed)
    return "\n".join(
        [
            "🃏 Memory: find the pairs",
            f"{len(state.board)} cards, {face_down} still face down.",
            _memory_board_line(state),
            "Say two card numbers to flip them, e.g. '3 5'.",
        ]
    )


def apply_trivia_answer(state: GameState, who: str, answer: str, star_value: int = 1) -> dict[str, Any]:
    """Score one answer. A round closes on the first correct answer, when every
    enlisted player has answered wrong, or when the question has expired."""
    if state.over:
        # A finished session: stragglers are ignored, and nothing may touch the
        # cleared question state below.
        return {
            "ignored": True,
            "correct": False,
            "player": None,
            "stars": None,
            "round_complete": None,
            "leaderboard": [(p.name, p.stars) for p in state.leaderboard],
        }
    key = state.canonical(who)
    if key is None:
        # Not in the roster that started this session: ignore silently.
        return {
            "ignored": True,
            "correct": False,
            "player": None,
            "stars": None,
            "round_complete": None,
            "leaderboard": [(p.name, p.stars) for p in state.leaderboard],
        }
    if key in state.answered:
        player = state.players.get(key)
        return {
            "duplicate": True,
            "correct": False,
            "player": player.name if player else key,
            "stars": player.stars if player else 0,
            "round_complete": None,
            "leaderboard": [(p.name, p.stars) for p in state.leaderboard],
        }
    correct = is_correct(answer, state.answers)
    if (
        not correct
        and state.previous_answers
        and time.time() - state.question_started_at < TRIVIA_LATE_ANSWER_SECONDS
        and is_correct(answer, state.previous_answers)
    ):
        # Meant for the question that just closed: it neither scores nor
        # uses up this player's one guess on the new question.
        player = state.session_player(key, fallback=who)
        return {
            "late": True,
            "correct": False,
            "player": player.name,
            "stars": player.stars,
            "round_complete": None,
            "leaderboard": [(p.name, p.stars) for p in state.leaderboard],
        }
    player = state.session_player(key, fallback=who)
    state.answered.add(key)
    player.attempts += 1
    complete: str | None = None
    if correct:
        player.correct += 1
        player.stars += star_value
        state.last_correct = True
        state.correct_count += 1
        complete = "correct"
    else:
        state.last_correct = False
        waiting = state.roster_keys if state.roster else set(state.players)
        if waiting and waiting <= state.answered and (state.roster or len(waiting) > 1):
            complete = "all_wrong"
        elif (
            state.question_started_at
            and time.time() - state.question_started_at > TRIVIA_ROUND_SECONDS
        ):
            complete = "timeout"
    return {
        "correct": correct,
        "player": player.name,
        "stars": player.stars,
        "round_complete": complete,
        "leaderboard": [(p.name, p.stars) for p in state.leaderboard],
    }


def _memory_pick(state: GameState, token: str) -> int | None:
    """The card a token names. Players type the number printed on the card
    ("3", "card 3"), so a token with no card number in it is ignored."""
    digits = re.sub(r"[^0-9]", "", str(token or ""))
    if not digits:
        return None
    index = int(digits) - 1
    return index if 0 <= index < len(state.board) else None


def apply_memory_flip(state: GameState, who: str, words: list[str]) -> dict[str, Any]:
    """Flip two numbered cards. A pair is kept face up, a miss flips back."""
    player = state.player(who)
    picks: list[int] = []
    for token in words:
        index = _memory_pick(state, token)
        if index is not None and index not in picks:
            picks.append(index)
        if len(picks) == 2:
            break
    if not picks:
        return {
            "flipped": [],
            "matched": False,
            "stars": player.stars,
            "message": f'Call two cards by number, 1 to {len(state.board)} - e.g. "2 7".',
        }
    if len(picks) == 1:
        # A peek, not a turn: the card is named and flips back. Keeping it face
        # up left it out of every later pair, so its partner could never be
        # matched and the game could not finish.
        index = picks[0]
        return {
            "flipped": [state.board[index]],
            "matched": False,
            "stars": player.stars,
            "message": f'Card {index + 1} is {state.board[index]}. Call two cards to flip a pair - e.g. "{index + 1} 4".',
        }

    first, second = picks
    if first in state.revealed or second in state.revealed:
        return {
            "flipped": [],
            "matched": False,
            "stars": player.stars,
            "message": "One of those is already face up. Pick two cards that are face down.",
        }
    state.revealed.extend((first, second))
    flipped_words = [state.board[first], state.board[second]]
    if state.board[first] == state.board[second]:
        player.stars += 1
        state.round += 1
        if len(state.revealed) == len(state.board):
            state.over = True
        return {
            "flipped": flipped_words,
            "matched": True,
            "stars": player.stars,
            "leaderboard": [(p.name, p.stars) for p in state.leaderboard],
            "message": f"Pair found! {flipped_words[0]} and {flipped_words[1]}.",
        }

    # Miss: hide the two wrong cards again.
    state.revealed = [i for i in state.revealed if i not in picks]
    return {
        "flipped": flipped_words,
        "matched": False,
        "stars": player.stars,
        "message": f"Not a pair: {flipped_words[0]} and {flipped_words[1]} flip back.",
    }


def draw_mask(secret: str, hints_shown: int = 0) -> str:
    """The secret as the room sees it: every letter hidden, the last ones
    revealed as hints unlock. Spaces stay, so a two-word secret keeps its
    shape ("tr______ chest")."""
    letters = [i for i, ch in enumerate(secret) if ch != " "]
    revealed = set(letters[-hints_shown:]) if hints_shown else set()
    return "".join(ch if ch == " " or i in revealed else "_" for i, ch in enumerate(secret))


def draw_prompt(state: GameState) -> str:
    """What the room sees when a round starts. Never the secret itself."""
    drawer = state.roster_names.get(state.drawer) or state.drawer
    letters = sum(1 for ch in state.secret if ch != " ")
    return "\n".join(
        [
            f"🎨 Draw & Guess - round {state.round} of {state.session_len}",
            f"{drawer} is drawing. Paper and pencil, go!",
            f"Word: {draw_mask(state.secret, state.hints_shown)} ({letters} letters)",
            f"Type your guess in chat - {DRAW_ROUND_SECONDS} seconds a round.",
        ]
    )


def _advance_draw(state: GameState) -> dict[str, Any]:
    """Close the finished round and set up the next one: the next drawer in
    the rotation draws the next word. The last round ends the session."""
    if state.round >= state.session_len:
        state.over = True
        return {"finished": True, "leaderboard": [(p.name, p.stars) for p in state.leaderboard]}
    state.round += 1
    if state.drawers:
        try:
            current = state.drawers.index(state.drawer)
        except ValueError:
            current = -1
        state.drawer = state.drawers[(current + 1) % len(state.drawers)]
    if state.round - 1 < len(state.words):
        state.secret = state.words[state.round - 1]
    state.wrong_guesses = 0
    state.hints_shown = 0
    state.draw_started_at = time.time()
    return {
        "finished": False,
        "drawer": state.drawer,
        "round": state.round,
        "leaderboard": [(p.name, p.stars) for p in state.leaderboard],
    }


def apply_draw_guess(state: GameState, who: str, guess: str) -> dict[str, Any]:
    """Score one typed guess. The artist never guesses their own word; a
    correct guess scores the guesser and the artist and moves to the next
    round; wrong guesses unlock a letter of the word every DRAW_HINT_EVERY
    tries; a round left open past DRAW_ROUND_SECONDS closes on the clock with
    the word revealed."""
    board = [(p.name, p.stars) for p in state.leaderboard]
    if state.over:
        return {
            "ignored": True,
            "correct": False,
            "player": None,
            "stars": None,
            "round_complete": None,
            "leaderboard": board,
        }
    key = state.canonical(who)
    if key is None:
        # Not in the roster that started this session: ignore silently.
        return {
            "ignored": True,
            "correct": False,
            "player": None,
            "stars": None,
            "round_complete": None,
            "leaderboard": board,
        }
    drawer_key = state.drawer
    drawer_name = state.roster_names.get(drawer_key) or drawer_key
    if key == drawer_key:
        # The artist is drawing, not guessing.
        player = state.session_player(key, fallback=who)
        return {
            "ignored": True,
            "artist": True,
            "correct": False,
            "player": player.name,
            "stars": player.stars,
            "round_complete": None,
            "leaderboard": board,
        }
    player = state.session_player(key, fallback=who)
    secret = state.secret  # read before the round advances and replaces it
    if is_correct(guess, [secret]):
        player.correct += 1
        player.stars += 1
        # The artist earns a star too: their drawing got it guessed.
        state.session_player(drawer_key, fallback=drawer_key).stars += 1
        advanced = _advance_draw(state)
        return {
            "correct": True,
            "player": player.name,
            "stars": player.stars,
            "secret": secret,
            "drawer": drawer_name,
            "drawer_key": drawer_key,
            "round_complete": "correct",
            **advanced,
        }
    player.attempts += 1
    state.wrong_guesses += 1
    hint = False
    letters = sum(1 for ch in secret if ch != " ")
    if state.wrong_guesses % DRAW_HINT_EVERY == 0 and state.hints_shown < letters:
        state.hints_shown += 1
        hint = True
    complete: str | None = None
    if state.draw_started_at and time.time() - state.draw_started_at > DRAW_ROUND_SECONDS:
        complete = "timeout"
    result: dict[str, Any] = {
        "correct": False,
        "player": player.name,
        "stars": player.stars,
        "secret": secret,
        "drawer": drawer_name,
        "drawer_key": drawer_key,
        "hint": hint,
        "mask": draw_mask(secret, state.hints_shown),
        "round_complete": complete,
        "leaderboard": [(p.name, p.stars) for p in state.leaderboard],
    }
    if complete == "timeout":
        result.update(_advance_draw(state))
    return result


# Words a reply may wrap around its real choice: "choice 2", "go with the
# lantern", "I pick number two". Stripped before the number or the choice's own
# words are read, so the polite wrapper never decides the story.
_STORY_ORDER_WORDS = frozenset({
    "choice", "choices", "option", "options", "number", "pick", "choose", "go", "with",
    "please", "let", "me", "my", "i", "want", "would", "like", "take",
})

_DIGIT_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}


def _story_choice_index(choices: list[dict[str, Any]], text: str) -> int | None:
    """Which choice a reply means: a number ("2", "choice two") or the words of
    the choice itself. Returns a 0-based index, or None when the reply picks
    nothing. A number wins; a worded reply must have every word it said appear
    in one choice (a single distinctive word takes the first choice holding
    it), so "follow the stream" moves the story and "banana" does not."""
    words = [w for w in normalize(text).split() if w not in _FILLER_WORDS and w not in _STORY_ORDER_WORDS]
    if not words:
        return None
    lead = words[0]
    number = int(lead) if lead.isdigit() else _DIGIT_WORDS.get(lead, 0)
    if number:
        return number - 1 if 1 <= number <= len(choices) else None
    given = [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words]
    if not given:
        return None
    for i, choice in enumerate(choices):
        wanted = _answer_words(str(choice.get("text", "")))
        if len(given) == 1:
            if any(_same_word(given[0], w) for w in wanted):
                return i
        elif all(any(_same_word(g, w) for w in wanted) for g in given):
            return i
    return None


def story_prompt(state: GameState) -> str:
    """What the room sees: the current passage and its numbered choices. An
    ending passage renders as its final text alone."""
    story = state.story or {}
    passages = story.get("passages") or {}
    passage = passages.get(state.passage) or {}
    lines = [f"📖 Story adventure - {story.get('title') or 'the story'}", str(passage.get("text") or "")]
    choices = list(passage.get("choices") or [])
    if choices:
        lines.append("")
        lines.append("What happens next?")
        lines.extend(f"{i + 1}. {choice.get('text')}" for i, choice in enumerate(choices))
        lines.append("")
        lines.append("Reply with a number to choose - anyone in the room can pick.")
    return "\n".join(lines)


def apply_story_choice(state: GameState, who: str, choice: str) -> dict[str, Any]:
    """Move the story one passage on the strength of one reply.

    A reply is a choice when it is a number ("2", "choice two") or the words of
    one of the passage's choices. A valid choice scores the chooser a star and
    moves the whole room on; the passage with no choices left is the ending.
    Anything else is quietly ignored, exactly like a wrong trivia answer: the
    story waits and the chat stays clean."""
    board = [(p.name, p.stars) for p in state.leaderboard]
    if state.over or not state.story:
        return {"ignored": True, "valid": False, "player": None, "stars": None, "leaderboard": board}
    key = state.canonical(who)
    if key is None:
        # Not in the roster that started this story: ignore silently.
        return {"ignored": True, "valid": False, "player": None, "stars": None, "leaderboard": board}
    story: dict[str, Any] = state.story
    passages: dict[str, Any] = story.get("passages") or {}
    passage = passages.get(state.passage) or {}
    choices = list(passage.get("choices") or [])
    index = _story_choice_index(choices, choice)
    player = state.session_player(key, fallback=who)
    if index is None:
        return {"ignored": False, "valid": False, "player": player.name, "stars": player.stars, "leaderboard": board}
    goto = str(choices[index].get("goto") or "")
    next_passage = passages.get(goto)
    if next_passage is None:
        # A broken graph never strands the room: treat it as no choice.
        return {"ignored": False, "valid": False, "player": player.name, "stars": player.stars, "leaderboard": board}
    state.passage = goto
    player.stars += 1
    player.correct += 1
    result: dict[str, Any] = {
        "valid": True,
        "ending": False,
        "player": player.name,
        "stars": player.stars,
        "passage": str(next_passage.get("text") or ""),
        "title": str(story.get("title") or "the story"),
        "leaderboard": [(p.name, p.stars) for p in state.leaderboard],
    }
    if not next_passage.get("choices"):
        state.over = True
        result["ending"] = True
    return result


def game_card(state: GameState, headline: str, detail: str | None = None) -> dict[str, Any]:
    """The envelope a game posts into the room."""
    card: dict[str, Any] = {"kind": "game", "title": headline[:120]}
    if detail:
        card["detail"] = detail[:200]
    if state.players:
        card["stats"] = [
            {"label": p.name, "value": f"{p.stars} ⭐"} for p in state.leaderboard[:5]
        ]
    return card


def leaderboard_card(
    headline: str,
    *,
    detail: str | None = None,
    standings: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """A Talk leaderboard card.

    Unlike ``game_card`` this does not need a live ``GameState``: callers pass
    ready-made ``(label, value)`` rows, so scheduled game nights can post a
    standings card before or after a room game runs.
    """
    card: dict[str, Any] = {"kind": "game", "title": str(headline or "Leaderboard")[:120]}
    if detail:
        card["detail"] = str(detail)[:200]
    rows = [(str(label)[:60], str(value)[:40]) for label, value in (standings or []) if str(label).strip()]
    if rows:
        card["stats"] = [{"label": label, "value": value} for label, value in rows[:10]]
    return card


def encode_game_card(text: str, card: dict[str, Any]) -> str:
    return f"{text.strip()}\n\n{FENCE}\n{__import__('json').dumps(card)}\n{FENCE}"


def env_flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}
