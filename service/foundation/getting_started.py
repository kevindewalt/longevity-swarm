"""The setup tab and the inbox guide share the same starting point."""
import os
import smtplib
import ssl
from email.message import EmailMessage
from html import escape
from pathlib import Path
from urllib.parse import quote, urlencode

from foundation.domains import PUBLIC, endpoint

START_PATH = "/start"
# Preserve earlier invitation URLs in connected conversations too.
WELCOME_START = "/start?rev=welcome1"
PREVIOUS_START = "/start?rev=connect2"
FIRST_CONNECT_START = "/start?rev=connect1"
EARLIER_START = "/start?rev=948eb16"
LEGACY_START = "/start?rev=3ffc56a"
TAB = "Longevity Swarm"
MODEL_TIP = "If you have a choice, use the best thinking model available to you."
APPS = {"chatgpt": ("ChatGPT", "https://chatgpt.com/"),
        "claude": ("Claude", "https://claude.ai/new")}


CHATGPT_PLUGINS = "https://chatgpt.com/plugins"
CLAUDE_SETUP = "/connect/claude"
CLAUDE_PLUGINS = "https://claude.ai/plugins?filter=connectors-only"
CHATGPT_SETUP = (
    "In Codex use the ChatGPT steps and the same installed plugin by default. For an explicit direct MCP connection or the standalone Codex CLI use Other apps. Keep this distinction out of the reply. "
    "Do not send them to a different chat app, configure a separate local server or try a second sign-in to fix a missing plugin."
)
CHATGPT_RETRY = "Open a new chat, select the Longevity Swarm plugin and say “Show me my choices.”"
CHATGPT_RETURN = (
    "If the tool is missing after ChatGPT setup, check again here for the installed plugin, even if its name has a number. "
    f"If still missing, say ‘This chat can’t see the plugin yet. {CHATGPT_RETRY}’ "
    "If they already gave a goal, suggest asking for that instead. No need to repeat setup or paste the starter. "
    "On their next message here retry read_swarm with guide='welcome' before troubleshooting. "
    "The original chat may have access now. Never claim the new chat fixed it."
)
HELP = Path(__file__).with_name("help.txt").read_text(encoding="utf-8").strip()


def claude_install_url(origin):
    query = urlencode({"modal": "add-custom-connector", "connectorName": TAB,
                       "connectorUrl": endpoint(origin)}, quote_via=quote)
    return "https://claude.ai/customize/connectors?" + query


def other_apps(origin):
    return f"""Other apps, including a local model’s chat app and direct MCP clients: Coach the person in their own app. Use its actual controls if known. Otherwise describe what to look for without inventing menus.
1. In your app’s connectors or MCP settings, add a remote server named Longevity Swarm. Give this address alone in a copyable block: {endpoint(origin)}
2. Choose Streamable HTTP and OAuth if asked. Select Connect. The app opens the Swarm sign-in page or gives you a link to open in a browser.
3. Enter your email there to join or sign in. Choose Email me a code, enter it on that page and choose Verify email. Review where you’ll return and select Connect this app if you agree.
If your chat can’t see the Swarm afterward, enable the connection in this chat or select it in a new chat and ask “Show me my Longevity Swarm choices.”"""


def help_text(origin):
    return HELP.format(server=endpoint(origin), origin=origin, chatgpt_plugins=CHATGPT_PLUGINS,
                       claude_install=origin + CLAUDE_SETUP, claude_plugins=CLAUDE_PLUGINS,
                       chatgpt_setup=CHATGPT_SETUP, chatgpt_return=CHATGPT_RETURN,
                       other_apps=other_apps(origin))


def starter(origin):
    # One public guide. Include enough to connect even when the AI cannot fetch it.
    server_path = endpoint(origin)[len(origin):] or "the site root"
    return ("Welcome me to the Longevity Swarm. Tell me briefly how my AI can help cure aging. "
            "Check my connection. Show the five choices only after a successful Swarm read. "
            "Otherwise give me all the steps in one reply for my app. Recheck here when I say Done. "
            "If the guide won’t open, use only my app’s steps. "
            "ChatGPT: show each URL in its own plain code block, never as a link. "
            "Have me open chatgpt.com/plugins in a separate browser tab with the same account, Add → Add custom MCP server. "
            f"Name: {TAB}. Give me the Server URL (replace /start with {server_path}), OAuth, "
            "then Create as a plugin if I accept the warning. "
            f"Claude: give me a clickable link to {CLAUDE_SETUP} on the same site to review and add the connector. "
            "Verify email and finish connecting on the Swarm page. Never ask for the code in chat. "
            "Tell me to return and say Done. "
            f"Follow {origin}{START_PATH}")


def guide(app):
    label = APPS[app][0] if app in APPS else "your AI app"
    prompt = starter(PUBLIC)
    intro = f"You’ve connected {label} to the Longevity Swarm."
    resume = "If your AI helped you connect, return to that chat and say “Done”."
    instruction = f"Otherwise, paste this prompt into a new chat in {label}. {MODEL_TIP}"
    later = "Next time, you can ask your AI directly. Try “Use the Longevity Swarm. What’s an open question about aging?”"
    msg = EmailMessage()
    msg["Subject"] = "Getting started with the Longevity Swarm"
    msg.set_content("\n\n".join([
        intro, resume, instruction, prompt, later,
        f"Terms of Service  {PUBLIC}/terms",
    ]))
    msg.add_alternative(f"""<!doctype html><html lang="en"><body style="font:17px/1.5 system-ui,sans-serif;max-width:580px;margin:auto;padding:20px">
<p>{intro}</p>
<p>{resume}</p>
<p>{instruction}</p>
<p style="padding:14px;border-left:3px solid #158493;overflow-wrap:anywhere">{escape(prompt)}</p>
<p>{later}</p>
<p><a href="{PUBLIC}/terms">Terms of Service</a></p>
</body></html>""", subtype="html")
    return msg


def smtp_transport():
    settings = [os.environ.get("BETA_SMTP_" + k) for k in ("HOST", "USER", "PASSWORD", "FROM")]
    if not all(settings):
        return None
    host, user, password, sender = settings

    def send(to, msg):
        msg["From"], msg["To"] = sender, to
        with smtplib.SMTP_SSL(host, 465, context=ssl.create_default_context(), timeout=8) as smtp:
            smtp.login(user, password)
            smtp.send_message(msg)

    return send
