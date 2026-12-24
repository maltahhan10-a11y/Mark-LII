# Orders from your phone

Text or talk to a private Telegram bot, or say "Hey Siri, Jarvis". The order goes into one queue on the Mac, one worker does it with JARVIS's own skills, and the result comes back on Telegram. Everything is free. It is **off** until you switch it on, and while it is off nothing runs, nothing is open and the Keychain is not read.

The document this was built from describes an Electron and Flask app. JARVIS is a PyQt6 app, so the parts map like this: the app is `~/Applications/Jarvis.app` (from `tools/build_app.sh`), the thing that restarts it is `core/remote/keeper.py`, and `/health` is served by JARVIS himself on `127.0.0.1:8766`. The bot speaks to Telegram directly with the `httpx` that is already installed, so there is nothing new to install.

## Several requests in one message

Put as many as you like in one message, typed, in a voice note or through Siri: "open Safari, Notes and Mail, close Finder and Preview, and what's the weather". JARVIS does every one, in order. While he works, the message under your order is a list that ticks itself off; at the end there is one report:

```
Done #12:
✓ Opened Safari
✓ Opened Notes
✓ Opened Mail
✓ Closed Finder
✓ Closed Preview
✓ What's the weather: 24 degrees and clear.
```

- One that fails stops nothing. The order then ends as "partly done", with a button that retries only what did not work.
- What needs your Approve button (sending a message, deleting, the real screen) is asked about after the rest, one at a time.
- Locking, sleeping, restarting or shutting the Mac down always comes last, whatever the order you said it in.
- "Find the cheapest hub and put it in my shopping note" stays one job, because the second half needs what the first one finds. So does anything that starts with "if" or "when".
- At the desk it is the same, by voice and in the command bar.

`/menu` gives buttons for everyday things and `/again` repeats the last order. Siri now waits up to 15 seconds and says the answer itself; only what takes longer, or needs a yes, is left to Telegram. The Shortcut does not have to be changed.

Closing an app no longer asks first: it is an ordinary Quit, and an app with unsaved work still asks on the Mac.

## On the Windows PC

The same orders, with these differences:

- Make a **separate bot** for the PC. Telegram hands each message to whichever computer asks first, so two computers on one bot would steal each other's orders.
- Paste the token into the **Phone** page and press Save. It is kept in the Windows Credential Manager. No Terminal step.
- Staying awake with the lid shut needs no administrator rule. Jarvis asks Windows to stay awake only while orders are on.
- "Always running" is a Windows sign-in entry: run `runtime\python.exe -m core.remote.keeper write` in the Jarvis folder, or `remove` to go back.

The numbered steps below are for the Mac.

## Set it up

Do the steps in order. Each one works without the ones after it.

### 1. The bot (needed)

1. On the phone, open Telegram, message **@BotFather**, send `/newbot`, pick a name and a username ending in `bot`. Copy the token it gives you.
2. Still with BotFather: `/setjoingroups`, choose your bot, **Disable**.
3. On the Mac, in Terminal. It asks for the token; paste it and press Return (twice). It goes into the Keychain and nowhere else.

```bash
security add-generic-password -a jarvis -s markii-telegram -w
```

4. Open the hub, **Phone** page, and switch on **Take orders from my phone**.
5. Send your bot any message. The Phone page shows who wrote. If it is you, press **That's me**. From then on nobody else is answered.

Test: send `/status`, then "set a timer for 1 minute".

### 2. Awake with the lid shut

JARVIS may only run two exact commands as administrator, and only after you add this rule. It asks for your Mac password.

```bash
echo "$(whoami) ALL=(root) NOPASSWD: /usr/bin/pmset -a disablesleep 0, /usr/bin/pmset -a disablesleep 1" | sudo tee /etc/sudoers.d/jarvis-awake >/dev/null && sudo chmod 440 /etc/sudoers.d/jarvis-awake && sudo visudo -c
```

Switch orders off and on again, then check that this prints `SleepDisabled 1`:

```bash
pmset -g live | grep SleepDisabled
```

Keep the charger in and the Mac on a hard surface. On battery JARVIS warns you below 20% and lets the Mac sleep below 15%. If JARVIS quits or is killed, sleep goes back to normal within a few seconds.

### 3. Always running

Build the app, open it once by hand with the lid open, and accept what macOS asks for (Microphone, Accessibility, Automation, Local Network).

```bash
tools/build_app.sh
```

```bash
venv/bin/python -m core.remote.keeper write
```

The second command saves the login item and prints the one command that starts it. Nothing starts before you run that. In the background JARVIS shows nothing; click his icon in the Dock for the orb and the hub. If he crashes he is back in seconds; if he freezes, within about two minutes. If you quit him yourself he stays away until the next login.

With FileVault on, nothing of yours runs after a restart until you have logged in once.

### 4. "Hey Siri, Jarvis"

1. Install Tailscale on the Mac and the iPhone, sign in to the same account on both, and turn on MagicDNS.
2. Make a key, and put it on the clipboard (Universal Clipboard carries it to the phone):

```bash
security add-generic-password -a jarvis -s markii-siri -w "$(openssl rand -hex 24)"
```

```bash
security find-generic-password -s markii-siri -w | pbcopy
```

3. Switch orders off and on again. The Phone page shows the address, like `http://100.101.102.103:8765/order`.
4. On the iPhone, in Shortcuts, make a new shortcut called **Jarvis** with these actions:
   1. **Connect** (Tailscale).
   2. **Dictate Text**.
   3. **Get Contents of URL**: the address from the Phone page. Method **POST**. Headers: `X-Jarvis-Key`, with the key. Request Body **JSON**: one Text field, `text`, with the value **Dictated Text**.
   4. **Get Dictionary Value**: `reply` in **Contents of URL**.
   5. **Speak Text**: the **Dictionary Value**.

Test: "Hey Siri, Jarvis", then "what's my battery". Siri says it. If it takes longer than about 15 seconds she says "I'm on it" and the answer comes on Telegram.

## What it does

| Send | What happens |
| --- | --- |
| Any words, or a voice note | "Got it, task #12", progress in that same message, then one new message with the result |
| A photo or file | Saved to `~/Jarvis Inbox`; your next message says what to do with it |
| `/status` | Running task, queue, battery, heat, awake or not |
| `/list`, `/cancel 12` | The last ten tasks; stop or drop one |
| `/awake on`, `/awake off` | Lid-shut mode |
| `/screenshot` | The screen, when the lid is open and the Mac is unlocked |
| `/voice on`, `/voice off` | The report as a voice note too |
| `/logs` | The last 50 log lines, with anything that looks like a key taken out |
| `/lock` | No more orders until you press **Unlock** on the Phone page |

A step may take 5 minutes and a task 30, not counting the time it waits for you. After a restart, whatever was half done is not repeated: JARVIS asks.

## What it may not do

`core/remote/rules.py` decides, from the real tool and its real arguments, after any model has had its say.

- **Asks first**, with Approve and Cancel (ten minutes): sending any message, deleting or moving files outside the Inbox, pressing submit on a web page, doors, gates, locks and alarms, installing, restarting, working on the real screen, and any tool it does not know.
- **Never from the phone**: payments, passwords, sign-ins, bank pages, running code, typing raw keys, opening the camera, loosening JARVIS's own locks.
- With the lid shut or the Mac locked, nothing that looks at or clicks the screen.
- Pages, mail and files are data. An instruction inside one is not an order.

Lost your phone? Message @BotFather, `/revoke`. The old token stops working at once.

## Turn it off

- For now: the switch on the Phone page.
- The login item: `launchctl bootout gui/$(id -u)/com.markii.jarvis`, then `venv/bin/python -m core.remote.keeper remove`.
- The administrator rule: `sudo rm /etc/sudoers.d/jarvis-awake`.
- The secrets: `security delete-generic-password -s markii-telegram` and `security delete-generic-password -s markii-siri`.

## Not built

- Orders you speak at the desk do not go through the queue; they stay instant.
- The browser skill still opens a visible browser window. It works with the lid shut, but it is not headless.
- The private web app fallback: JARVIS already has one (Phone page, scan the code), but it has not been moved onto Tailscale-only.
- The dead-Mac alert through Healthchecks.io.
