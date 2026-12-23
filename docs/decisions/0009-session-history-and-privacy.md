# 0009. Session-only chat history, no logging or analytics

- Status: Accepted
- Date: 2026-12-10
- Amended: 2026-12-16 by [0016](0016-follow-up-search-and-summary.md) (how the summary is written; earlier questions steer the search); 2026-12-22 by [0005](0005-serverless-deployment.md) (logs also hold the zone ID)

## Context

Follow-up questions ("what about in winter?") need earlier turns of the conversation, but Claude keeps no memory between requests, so the context is resent with every question and paid for each time. The app is a public demo: it should remember nothing about its visitors.

## Decision

- **History lives in the browser only,** in memory. A reload or the "New chat" button clears it. Nothing is stored on the server.
- **Conversation context sent to Claude:** the last 3 exchanges verbatim, plus a short plain-English running summary of the conversation. The answer call itself rewrites the summary with every reply ([0016](0016-follow-up-search-and-summary.md)), so there is no separate summary call.
- **The backend stays stateless:** it returns the updated summary with each answer, and the browser sends it back with the next question. The summary is treated like any user input: length-limited, delimited in the prompt, never followed as instructions.
- **Earlier turns carry only their text,** never their chunks; their questions also steer the search for a follow-up ([0016](0016-follow-up-search-and-summary.md)).
- **No logging of questions or answers, no analytics, no tracking cookies.** Lambda logs hold errors, timings and the zone ID only (*amended 2026-12-22* by [0005](0005-serverless-deployment.md): the warm route logs which data centre a copy runs in, never anything about a visitor) and expire after 14 days. The daily cap counter records how many questions were asked, never their content or who asked.
- The footer states that questions are sent to Anthropic's Claude API to generate answers and aren't stored by this app.

## Alternatives considered

- **Resend the whole conversation:** exact memory, but cost grows with every turn and long chats eventually reach the model's context limit.
- **Resend only the last N messages:** simple, but the start of a long conversation is forgotten entirely.
- **Server-side sessions:** survive reloads, but store visitor data and add state to a stateless backend.
- **Logging questions to improve answers:** useful for finding bad answers, but stores what visitors type. An opt-in feedback button is a possible later addition.
- **Compressed or coded summaries:** unusual notation often costs more tokens than plain English and is understood less reliably.

## Consequences

- Cost per question stays roughly flat however long the conversation runs.
- A summary can drop a detail from early in a long conversation.
- Without logs, bad answers are found through the evaluation set rather than real traffic.
