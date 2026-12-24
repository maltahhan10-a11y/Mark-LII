---
name: morning-brief
description: A short spoken start to the day - what is on the calendar, what is due, what mail is waiting, the weather, and the one thing to deal with first. Use when the user says good morning, asks "what's my day", "brief me", "what have I got today", or wants a daily routine built around it. Not for a news round-up on its own (use web_search).
version: 1.0.0
license: MIT
allowed-tools: [apple_native, apple_reminders, todoist_control, weather_report, timer]
---

# Morning brief

Under 45 seconds spoken. The user is getting dressed, not reading a report.

## Gather (these only read, so ask for them all in one turn)

1. `apple_native action=calendar_events days_ahead=1`
2. `apple_reminders` - what is due today or overdue. If Todoist is set up, `todoist_control` too.
3. `weather_report` for where they are.
4. `apple_native action=mail_unread` - the count only. Do not open messages.

If one of them fails, leave it out and say so in three words ("mail isn't reachable"). Never guess at what it would have said.

## Say it in this order

1. The first fixed thing and when: "Your first meeting is at nine thirty."
2. Anything that clashes, or leaves under 15 minutes to get from one place to the next.
3. The rest of the day as a count and a shape: "three more, done by four."
4. Due or overdue tasks, at most three. Say how many are left.
5. Weather only if it changes something: rain, heat, a coat.
6. Unread mail as a number.
7. One suggestion for what to do first, and why, in a sentence.

Nothing on today? Say so in one sentence and stop after the weather.

## Afterwards

Offer one action at most, and only if the brief raised it ("shall I set a timer for when to leave?"). To make this happen every day, offer a `routine`.
