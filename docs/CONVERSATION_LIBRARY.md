# Shared chat parts

The family chat and the parents' private chat draw their messages with the same
parts, in `services/ui/src/components/conversation/`. A feature made for one is
there for the other. Their data never meets: the family chat runs on Nextcloud
Talk, the private chat on its own sealed store, and the shared parts know
neither.

## The parts

| Part | What it does |
| --- | --- |
| `MessageBubble` | The bubble: own or theirs, ring when open, large emoji, the effect it was sent with |
| `DayDivider`, `ReplyQuote`, `TypingIndicator` | The day line, what a message answers, the dots while an answer is written |
| `ReactionChips`, `ReactionBurst` | Reactions under a message, and the animation one plays |
| `EffectSendButton`, `EffectReveal` | Send with an effect: hold to pick, played once over the message |
| `LinkCard`, `LinkCardDraft` | A link's preview; a player loads nothing from its site before the tap |
| `AnimationToggle` | Pause and play on a GIF |
| `looks.ts` | What differs between the chats: `FAMILY_LOOK`, `PRIVATE_LOOK` |

## Rules

- A part gets what it shows as props and says what was tapped through callbacks.
  It never imports the API, the encryption, a session or a store.
  `boundaries.test.ts` fails if one does.
- A look is made of Tailwind classes, never colour values: the app's themes
  recolour classes, and a fixed colour would stay dark on a light theme.
- Try a new part in both chats, on a narrow phone, with long text.

## Sending with an effect

Hold the send button (or right-click it, or press the up arrow) and pick hearts,
confetti, fireworks or a gentle glow. The message goes at once. The effect plays
once on each device, for messages of the last 24 hours; "Sent with confetti"
stays under the text. With reduced motion switched on the emoji only fades in
and out. An effect goes with words, not with a photo or a voice note.

- **Family chat:** Talk has no place for it, so the gateway keeps the word beside
  the message id (`services/gateway/chat_effects.py`, `CHAT_EFFECTS_DIR`). Someone
  who opens the chat while the message is still being sent waits for its effect.
  The Nextcloud app shows the plain words. A failed message keeps its effect for
  Retry.
- **Private chat:** the word is inside the encrypted message. The server cannot
  tell that a message has one, and an older app shows only the text.

The list is in `services/ui/src/lib/messageEffects.ts`; a test keeps the
gateway's in step.
