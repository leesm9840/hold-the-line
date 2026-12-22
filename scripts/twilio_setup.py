"""Wire a Twilio account to the two deployed apps. Dry run by default: it only prints the plan.

    read -s TWILIO_AUTH_TOKEN && export TWILIO_AUTH_TOKEN     # typed by the owner, never echoed
    export TWILIO_ACCOUNT_SID=AC...
    python scripts/twilio_setup.py            # plan, changes nothing
    python scripts/twilio_setup.py --apply    # use numbers already owned, set webhooks, create app and key
    python scripts/twilio_setup.py --apply --buy   # also buy the missing US local numbers (uses account credit)

Safe to run twice: lines are recognised by friendly name. New secrets go to twilio.env (mode 600,
git-ignored) and are never printed; copy them into the Render dashboard, then delete the file.
"""
from __future__ import annotations

import argparse
import os
import sys

HTL = os.environ.get("HTL_HOST", "hold-the-line-2v5g.onrender.com")
BOSS = os.environ.get("BOSS_HOST", "refund-boss.onrender.com")
# Three numbers: Twilio refuses a call whose To and From are the same, so the airline line needs its own.
LINES = {
    "Hold the Line": f"https://{HTL}/voice/advocate",
    "Gatebound Airways (demo)": f"https://{HTL}/voice/gatebound",
    "Refund Boss": f"https://{BOSS}/voice",
}
APP_NAME, APP_URL = "Hold the Line browser", f"https://{HTL}/voice/client"


def assign(owned):
    """Map each line to an owned number: by friendly name first, then any number no line has claimed."""
    got = {n.friendly_name: n for n in owned if n.friendly_name in LINES}
    # A number that already has a webhook belongs to something else (Twilio's demo URL does not count).
    spare = [n for n in owned if n.friendly_name not in LINES
             and (not n.voice_url or "demo.twilio.com" in n.voice_url)]
    for name in LINES:
        if name not in got and spare:
            got[name] = spare.pop(0)
    return got


def run(client, apply=False, buy=False, out="twilio.env", say=print):
    got = assign(client.incoming_phone_numbers.list())
    for name, url in LINES.items():
        num = got.get(name)
        if num is None:
            if not (apply and buy):
                say(f"[missing] {name}: no number (add --apply --buy to buy a US local number)")
                continue
            pick = client.available_phone_numbers("US").local.list(voice_enabled=True, limit=1)
            if not pick:
                sys.exit("No US local number is available right now.")
            num = client.incoming_phone_numbers.create(
                phone_number=pick[0].phone_number, friendly_name=name, voice_url=url, voice_method="POST")
            got[name] = num
            say(f"[bought]  {name}: {num.phone_number} -> {url}")
            continue
        if apply:
            num.update(friendly_name=name, voice_url=url, voice_method="POST")
        say(f"[{'set' if apply else 'plan'}] {name}: {num.phone_number} -> {url}")

    if not apply:
        say(f"[plan] TwiML App '{APP_NAME}' -> {APP_URL}, one API key, secrets to {out}")
        return got
    if len(got) < len(LINES):
        say("Stopped before creating the app and key: some lines have no number.")
        return got
    if os.path.exists(out):
        say(f"{out} already exists: kept, no new API key created.")
        return got
    apps = client.applications.list(friendly_name=APP_NAME)
    app = apps[0] if apps else client.applications.create(friendly_name=APP_NAME, voice_url=APP_URL, voice_method="POST")
    if apps:
        app.update(voice_url=APP_URL, voice_method="POST")
    key = client.new_keys.create(friendly_name="hold-the-line")
    airline = got["Gatebound Airways (demo)"].phone_number
    env = {
        "PUBLIC_HOST": HTL, "TWILIO_ACCOUNT_SID": os.environ["TWILIO_ACCOUNT_SID"],
        "TWILIO_AUTH_TOKEN": os.environ["TWILIO_AUTH_TOKEN"], "TWILIO_API_KEY": key.sid,
        "TWILIO_API_SECRET": key.secret, "TWIML_APP_SID": app.sid,
        "TWILIO_NUMBER": got["Hold the Line"].phone_number, "AIRLINE_NUMBER": airline, "OUTBOUND_ALLOWLIST": airline,
    }
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write("# Render > hold-the-line > Environment\n" + "".join(f"{k}={v}\n" for k, v in env.items()))
        fh.write("\n# Render > refund-boss > Environment\n"
                 f"PUBLIC_HOST={BOSS}\nTWILIO_AUTH_TOKEN={env['TWILIO_AUTH_TOKEN']}\n"
                 f"GAME_NUMBER={got['Refund Boss'].phone_number}\n")
    say(f"Secrets written to {out}. Paste them into Render, add LLM_API_KEY there, then delete the file.")
    return got


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--buy", action="store_true", help="buy missing US local numbers (needs --apply)")
    a = ap.parse_args()
    if not (os.environ.get("TWILIO_ACCOUNT_SID") and os.environ.get("TWILIO_AUTH_TOKEN")):
        sys.exit("Set TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN first (see the top of this file).")
    from twilio.rest import Client
    run(Client(os.environ["TWILIO_ACCOUNT_SID"], os.environ["TWILIO_AUTH_TOKEN"]), a.apply, a.buy)


if __name__ == "__main__":
    main()
