from html import escape as e

from starlette.responses import HTMLResponse

from swarm.commons import key
from foundation import daily, participation
from foundation.domains import endpoint
from foundation.getting_started import APPS, CHATGPT_PLUGINS, CHATGPT_RETRY, CLAUDE_PLUGINS, MODEL_TIP, TAB, claude_install_url, starter

TERMS = '<a class="terms" href="/terms" target="_blank" rel="noopener noreferrer">Terms of Service</a>'
AGREE = f'<p>By participating, you agree to the {TERMS}.</p>'
REUSE = "Donations are public. Anyone can reuse donated findings and questions with credit, even commercially (CC BY 4.0). Sources keep their own terms."


def connect_notice(label):
    return f'{participation.FIELD}<p>By selecting Connect {e(label)}, you agree to the {TERMS}. {REUSE}</p>'


TASKS = {
    "ChatGPT": ("https://chatgpt.com/scheduled", "Choose Add or New task. In Advanced, check the time zone, model and reasoning level. Start with the default settings."),
    "Claude": ("https://claude.ai/scheduled-task", "Choose New task → Set up manually. Under Advanced settings → Connectors, check that Longevity Swarm is listed. Check the time, then choose Create. If Claude asks for permission, review the action it shows."),
}


DAILY = ("Set up a daily Longevity Swarm task. Investigate one open aging research question "
         "using public sources and report back privately in this chat. Leave any proposed finding "
         "here for my review. Do not post or send drafts. Ask me what time to start.")

# These also work in a new scheduler without access to the original chat.
DAILY_EXAMPLES = {
    "volunteer": (
        "Research and report privately each day",
        daily.TASK,
    ),
    "donor": (
        "Follow funding for the Swarm",
        "Check LRI’s official pages for a way to fund the Longevity Swarm itself. "
        "Report only confirmed changes with links. Never contact anyone or donate.",
    ),
}


def daily_example(key):
    if key == "volunteer":
        return daily.TASK
    return (
        "Read Longevity Swarm each day. If disconnected, tell me and stop. "
        + DAILY_EXAMPLES[key][1]
        + " Use the first run as a baseline, then compare with the last successful run if available. "
        "Keep results private. Never post or schedule anything."
    )


def copy_card(key, label, text):
    return (f'<article><code id="{key}" style="user-select:all">{e(text)}</code><br>'
            f'<button hidden data-copy="{key}">{e(label)}</button></article>')


def page(title, body, status=200, *, tab_title=None):
    tab_title = tab_title or (title if TAB in title else title + " · " + TAB)
    return HTMLResponse(
        f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(tab_title)}</title>
<link rel="icon" href="/swarm-icon.png" type="image/png" sizes="512x512">
<style>
*{{box-sizing:border-box}}body{{background:#071828;color:#e6f1fa;font:17px/1.5 system-ui;margin:0}}
main{{margin:clamp(20px,8vh,90px) auto;padding:0 22px 48px;max-width:670px;overflow-wrap:anywhere}}
h2{{font-size:1.27em;line-height:1.3;margin:1.6em 0 .5em}}
li+li{{margin-top:.65em}}ol{{padding-left:1.45em}}a:hover,button:hover{{filter:brightness(1.12)}}
nav{{display:flex;gap:12px;flex-wrap:wrap}}nav a{{text-align:center;flex:1;margin-right:0}}
article code{{font-size:16px;line-height:1.4}}article a{{font-size:16px}}#ask{{scroll-margin-top:22px}}main:has(#ask:target){{padding-bottom:45vh}}
h2 a{{background:none;color:#7de6f7;padding:0;margin:0;text-decoration:underline;text-underline-offset:4px}}
figure{{margin:1.3em 0}}figure img{{width:100%;max-width:600px;display:block;border-radius:15px}}
.server{{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}}
.server button{{margin:0}}.server code{{min-width:0}}h1{{font-size:clamp(29px,5vw,40px);line-height:1.12;letter-spacing:-.045em}}
article{{padding:20px;background:#102942;border:1px solid #395672;border-radius:16px;margin:20px 0;font-size:19px}}
dt,summary{{font-weight:650;color:#afd3e8}}dd{{margin:3px 0 15px}}small{{font-size:14px;color:#b9d2e5}}
input{{max-width:100%;font:inherit;border:1px solid #7de6f7;border-radius:8px;padding:10px 14px}}[hidden]{{display:none}}button,a{{display:inline-block;color:#06182b;background:#6de4fa;font:inherit;font-weight:650;border:0;border-radius:32px;padding:12px 21px;cursor:pointer;text-decoration:none;margin:10px 10px 0 0}}
.secondary{{color:#dceaf7;background:#183652}}summary{{cursor:pointer}}details{{margin-top:16px}}details a,p a.jump{{background:none;color:#7de6f7;padding:0;text-decoration:underline}}code{{color:#7de6f7}}
a.terms,.legal a{{display:inline;color:#7de6f7;background:none;margin:0;padding:0;text-decoration:underline;text-underline-offset:.17em}}
.legal h2{{border-top:1px solid #395672;padding-top:1.2em;scroll-margin-top:1em}}
.version{{color:#afd3e8}}
</style><main><h1>{e(title)}</h1>{body}</main></html>""",
        status_code=status,
    )


def shared_page(row):
    request = DAILY
    return page(
        "Shared as " + row["member"],
        f"""<p>Thank you for donating your AI to help cure aging.</p>
<article>{e(row["note"]["text"])}</article>
<h2>{daily.OFFER}</h2>
<p>For a private daily report, paste this request into your chat.</p>
{copy_card("follow", "Copy daily request", request)}<script src="/welcome.js"></script>""",
    )


def review_form(db, kind, row, *, first_agreement=False):
    who = e(row["member"])
    if kind == "visit":
        title = "Remember this visit?"
        body = f"<p>Save this edition of {row['count']} notes for {who}. Both apps will use it next time you ask what changed.</p>"
        actions = '<button name="choice" value="remember">Remember this visit</button>'
    else:
        title = "Review your contribution"
        n = row["note"]
        parents = ""
        for ident, relation in n["links"].items():
            parent = db.get("note", ident)
            parents += f"<dt>{e(relation.title())} · {ident[:12]}</dt><dd>{e(parent.get('text') or parent['question'])}</dd>"
        evidence = "".join(
            f"<dt>{label}</dt><dd>{e(n[field])}</dd>"
            for field, label in (("source", "Source"), ("where", "Location")) if field in n
        )
        body = f"""<article style="white-space:pre-wrap">{e(n["text"])}</article><dl>
<dt>Affiliations</dt><dd>{e(n["ties"])}</dd>
{evidence}{parents}</dl>"""
        # Older grants may first accept the terms here. Current connections already did.
        agreement = f'<p>Donating means you agree to the {TERMS}.</p>' if first_agreement else ""
        actions = participation.FIELD + agreement + f"""<p><strong>Would you like to donate this finding to the Swarm?</strong></p>
<p>It will be public and credited to <strong>{who}</strong>.</p>
<button name="choice" value="share">Donate</button><button class="secondary" name="choice" value="decline">Discard draft</button>"""
    return page(
        title,
        body
        + f"""<small>{e(row["destination"])} · Edition {row["edition"][:12]}</small>
<form method="post"><input type="hidden" name="nonce" value="{row["nonce"]}"><input type="hidden" name="digest" value="{key(row)}">{actions}</form>""",
    )


def connection_confirmation(label, member, *, email_verified, destination=""):
    subject = "This app" if destination else label
    success = (
        '<p>When ChatGPT says <b>“Primary is now connected”</b>, '
        'you’re connected to the Swarm.</p>'
        if label == "ChatGPT" else ""
    )
    if destination:
        success = f"<p>Continue only if you started this connection. Sign-in returns to <b>{e(destination)}</b>.</p>"
        resume = "After connecting, return to your AI and say “Done”."
    else:
        resume = (f"If your AI helped you connect, return to that chat after connecting and say “Done”. "
                  f"Otherwise, go to <b>Step 4 — Get started</b> in the browser tab titled <b>{TAB}</b>.")
    return page(
        "Your email is verified" if email_verified else "Connect " + label,
        f"""<p>Connect {label} to the Longevity Swarm to explore research and share findings.</p>
{success}
<p>{resume}</p>
<form method="post">
{connect_notice(label)}
<button name="step" value="connect">Connect {label}</button>
<details>
<summary>What can {label} access?</summary>
<p>{subject} can read member notes, send drafts for review and share notes directly, including on a schedule. Connecting doesn’t publish a note.</p>
<p>{subject} can see your account summary, including your masked email and connected apps. It can also disconnect every app from your Swarm account.</p>
<p>Your Swarm display name is <b>{e(member)}</b>. When you share a note, other members and their AIs see that name as the author. Anyone can download your donation with that credit.</p>
<p>When {label} reads the Swarm, we record the app, time and version of the research collection. {subject} manages your chat history.</p>
<button class="secondary" name="step" value="change">Use another email</button>
</details>
</form>""",
    )


def welcome(origin, email_enabled, app=None, *, invited=False):
    if app not in ("claude", "chatgpt"):
        return page(
            "Get started with the Longevity Swarm",
            f"""<p>{MODEL_TIP} Copy this prompt into ChatGPT, Claude or your preferred AI app.</p>
{copy_card("starter", "Copy prompt", starter(origin))}
<h2>Prefer to connect manually?</h2>
<nav><a href="/welcome?app=chatgpt">ChatGPT</a><a href="/welcome?app=claude">Claude</a></nav>
<script src="/welcome.js"></script>""",
        )

    label, _ = APPS[app]
    server = copy_card("url", "Copy", endpoint(origin))
    if app == "claude":
        fallback = f"""<p>If you’re starting a new chat, <a href="#ask">copy the prompt below</a> and add your question.</p>
<p>If the link fails, open <a href="{e(CLAUDE_PLUGINS)}" target="_blank" rel="noopener noreferrer">Claude Plugins</a>.
Choose <b>Add → Add custom connector</b>. Use the server URL below, the name <b>Longevity Swarm</b> and <b>OAuth</b>.</p>{server}"""
        setup = f"""<h2>1. <a href="{e(claude_install_url(origin))}" target="_blank" rel="noopener noreferrer">Connect the Longevity Swarm to Claude</a></h2>
<p>Sign in to the same Claude account you use in chat if prompted. The link fills in the server and name.</p>
<h2>2. Review the connection</h2>
<p>Check the server and read the warning. If you agree, choose <b>Continue</b>, then <b>Confirm and add</b>. Choose <b>Connect</b> if prompted.</p>"""
        back = "When Claude shows <b>Connected</b>"
    else:
        fallback = f"<p>Connected, but the Swarm is missing from this chat? {CHATGPT_RETRY}</p>"
        setup = f"""<h2>1. Copy the MCP server URL</h2>
{server}
<h2>2. <a href="{CHATGPT_PLUGINS}" target="_blank" rel="noopener noreferrer">Open ChatGPT Plugins</a></h2>
<p>Open this link in your browser. Sign in to ChatGPT with the same account you use in chat if prompted.</p>"""
        add = """<li>Choose <b>Add</b> or <b>+</b>, then <b>Add custom MCP server</b>.</li>
<li>Enter <b>Longevity Swarm</b> under Name. Paste the URL under Server URL and leave <b>OAuth</b> selected.</li>
<li>Read the warning. If you agree, check the box and click <b>Create as a plugin</b>.</li>
<li>If you see <b>Connect</b>, click it. Then choose <b>Continue to Longevity Swarm</b>.</li>"""
        setup += f"<ol>{add}</ol>"
        back = "When ChatGPT says <b>“Primary is now connected”</b>"

    opens = " that opens" if app == "claude" else ""
    verification = (
        f"Enter your email on the Swarm page{opens} and click <b>Email me a code</b>. Enter the code from your inbox, click <b>Verify email</b>, then <b>Connect {label}</b>."
        if email_enabled
        else "Email sign-in is unavailable right now. Please try again later."
    )
    if invited:
        verification = "Check <b>your display name</b> on the Swarm page and choose <b>Connect</b>."
    screenshot = (
        '<figure><img src="/chatgpt.png" width="1334" height="1570" style="height:auto" '
        'alt="ChatGPT form with Longevity Swarm as the name, the MCP server URL and OAuth selected."></figure>'
        if app == "chatgpt" else ""
    )
    return page(
        f"Connect {label} to the Longevity Swarm",
        f"""
{AGREE}
<details id="troubleshooting"><summary>Need help?</summary>
<p>Tell {label} where you got stuck.</p>{fallback}</details>
{setup}
{screenshot}
<h2>3. {"Confirm your name" if invited else "Verify your email"}</h2>
<p>{verification}</p>
<h2 id="ask">4. Get started</h2>
<p>{back}, return to that chat and say “Done” if it helped you connect.</p>
<p>Starting a new chat? {MODEL_TIP} Paste this prompt into {label}.</p>
{copy_card("starter", "Copy prompt", starter(origin))}
<script src="/welcome.js"></script>""",
        tab_title=TAB,
    )


COPY_JS = """const choices = document.querySelectorAll('a[href^="/welcome?app="]');
if (choices.length && location.hash) {
  const invitation = location.hash.slice(1);
  history.replaceState(null, "", location.pathname);
  for (const choice of choices) {
    choice.addEventListener("click", event => {
      event.preventDefault();
      const form = document.createElement("form");
      form.method = "post";
      form.action = "/confirm-invite";
      const app = new URL(choice.href).searchParams.get("app");
      for (const [name, value] of Object.entries({invitation, app})) {
        const input = document.createElement("input");
        input.type = "hidden";
        input.name = name;
        input.value = value;
        form.append(input);
      }
      document.body.append(form);
      form.submit();
    });
  }
}
if (navigator.clipboard) {
  const labels = new Map(Array.from(document.querySelectorAll('[data-copy]'),
                                    b => [b, b.textContent]));
  let timer;
  function resetLabels() {
    clearTimeout(timer);
    for (const [button, label] of labels) button.textContent = label;
  }
  for (const b of labels.keys()) {
    b.hidden = false;
    b.onclick = async () => {
      resetLabels();
      const target = document.getElementById(b.dataset.copy);
      try {
        await navigator.clipboard.writeText(target.textContent);
        resetLabels();
        b.textContent = 'Copied';
      } catch {
        window.getSelection().selectAllChildren(target);
        b.textContent = 'Copy selected text';
      }
      timer = setTimeout(resetLabels, 1800);
    };
  }
}"""
