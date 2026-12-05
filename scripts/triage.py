"""Ask any LLM with an OpenAI-compatible API to suggest priorities and quarters. Posts one issue; edits nothing.

Set repo secrets LLM_BASE_URL, LLM_API_KEY and the workflow input `model`. Free examples:
  Gemini:     https://generativelanguage.googleapis.com/v1beta/openai   model gemini-2.5-flash
  OpenRouter: https://openrouter.ai/api/v1                              model <any ':free' model>
  Groq:       https://api.groq.com/openai/v1                            model llama-3.3-70b-versatile
"""
import json, os, re, subprocess, sys, urllib.error, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hublib import issues as all_issues, load_conf  # noqa: E402

def state_or_start(body):
    """The issue's ## State section (the handoff, tracker#414), else the start of the body: never whole bodies."""
    m = re.search(r"^##\s*State\s*\n(.*?)(?=^---\s*$|^## )", body, re.M | re.S)
    return (m.group(1).strip() if m else body.strip())[:300]


repo, model, scope = os.environ["REPO"], os.environ["MODEL"], os.environ.get("SCOPE", "all")
proj = os.environ.get("PROJECT", "all")  # one project at a time keeps the prompt small as projects grow
base, key = os.environ["LLM_BASE_URL"].rstrip("/"), os.environ["LLM_API_KEY"]
# The repo is public: only the owner's and the bots' issues reach the LLM (anyone else's text could carry
# instructions). OWNERS: comma-separated logins, default the repo owner account.
owners = {o.strip().lower() for o in os.environ.get("OWNERS", "Fa-d").split(",") if o.strip()}
def trusted(i):
    login = ((i.get("author") or {}).get("login") or "").lower()
    return login in owners or login.endswith("[bot]") or login.startswith("app/")
if proj != "all":  # a project with its own issue repo (tracker#416) is triaged there, every issue in it
    _p = next((p for p in load_conf(private=False)["projects"] if p["slug"] == proj), {})
    if _p.get("issue_repo"):
        repo = _p["issue_repo"]
issues = [i for i in all_issues(repo, states=("OPEN",), labels=None if proj == "all" or repo != os.environ["REPO"] else [f"project:{proj}"], with_body=True)
          if trusted(i) and not any(l["name"] in ("digest", "metrics-digest") for l in i["labels"])
          and (scope == "all" or (i["milestone"] or {}).get("title") == scope)]
KEEP = re.compile(r"^(platform:|area:)|^(bug|needs:human|blocked|agent:ready)$")


def task_line(i):
    """One compact line per task (about 50 tokens): n | title | P/Size/Quarter/Stage | key labels | State or start."""
    f = i.get("issue_fields", {})
    meta = "/".join(x or "-" for x in (f.get("Priority"), f.get("Size"), f.get("Quarter") or (i["milestone"] or {}).get("title"),
                                       f.get("Stage")))
    labs = ",".join(l["name"].replace("platform:", "p:").replace("area:", "a:") for l in i["labels"] if KEEP.search(l["name"]))
    state = " ".join(state_or_start(i.get("body") or "").split())[:120]
    return f"{i['number']} | {i['title'][:90]} | {meta} | {labs} | {state}"


tasks = [task_line(i) for i in issues]
rules = open("runbooks/triage.md").read().split("# Prioritising (any LLM)")[1]

print(f"{len(tasks)} task(s), prompt about {len(chr(10).join(tasks)) // 4} tokens", file=sys.stderr)
prompt = (f"You triage a solo developer's task list. Rules:{rules}\n"
          "Return a markdown table: #, title, impact, urgency, effort, suggested priority, suggested quarter, one-line reason. "
          "Then list the 5 tasks to do next, in order, and any tasks that should be merged or split.\n\n"
          "Tasks, one per line: number | title | Priority/Size/Quarter/Stage | labels (p: platform, a: area) | "
          f"State or start of body:\n" + "\n".join(tasks))
req = urllib.request.Request(f"{base}/chat/completions",
                             data=json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}]}).encode(),
                             headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
try:
    raw = urllib.request.urlopen(req, timeout=120).read().decode()
except urllib.error.HTTPError as e:
    raise SystemExit(f"the LLM API {e.code}: {e.read().decode()[:500]}")
try:
    answer = json.loads(raw)["choices"][0]["message"]["content"]
except (ValueError, KeyError, IndexError):
    raise SystemExit(f"Unexpected the LLM API response: {raw[:500]!r}")
subprocess.run(["gh", "issue", "create", "-R", repo, "--label", "digest", "--title", f"Triage suggestions ({model}, {proj}, {scope})",
                "--body", answer + "\n\n_Suggestions only. Apply the ones you agree with on the board._"], check=True)
