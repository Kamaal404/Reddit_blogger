import json
import os
import re
from pathlib import Path
from urllib.parse import urlparse

import streamlit as st
import tldextract
import whois
import whoisit
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from langchain_community.tools.ddg_search import DuckDuckGoSearchRun

try:
    import praw
except ImportError:  # pragma: no cover - handled gracefully at runtime
    praw = None

# OpenRouter configuration
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_HEADERS = {
    "HTTP-Referer": "https://takedowngpt.local",
    "X-Title": "TakedownGPT",
}
DOTENV_PATH = Path(__file__).with_name(".env")
SITE_PROFILE_PATH = Path(__file__).with_name("stream.md")
SUBREDDIT_STORE_PATH = Path(__file__).with_name("subreddits.json")
REDDIT_REQUIRED_FIELDS = ("client_id", "client_secret", "username", "password", "user_agent")

if DOTENV_PATH.exists():
    load_dotenv(DOTENV_PATH)
else:
    load_dotenv()


@st.cache_data(show_spinner=False)
def load_site_profile() -> str:
    if SITE_PROFILE_PATH.exists():
        return SITE_PROFILE_PATH.read_text(encoding="utf-8")
    return ""


def normalize_subreddit_input(raw_value: str) -> str | None:
    if not raw_value:
        return None
    cleaned = raw_value.strip().rstrip("/")
    if not cleaned:
        return None

    lowered = cleaned.lower()
    candidate = lowered

    if lowered.startswith("http://") or lowered.startswith("https://"):
        parsed = urlparse(lowered)
        path_parts = [part for part in parsed.path.split("/") if part]
        if "r" in path_parts:
            r_index = path_parts.index("r")
            if r_index + 1 < len(path_parts):
                candidate = path_parts[r_index + 1]
        elif path_parts:
            candidate = path_parts[-1]
    elif lowered.startswith("r/"):
        candidate = lowered[2:]

    candidate = candidate.split("?")[0]
    candidate = candidate.split("#")[0]
    candidate = candidate.strip()
    if candidate.startswith("r/"):
        candidate = candidate[2:]
    candidate = candidate.split("/")[0]

    if not candidate:
        return None

    if not re.fullmatch(r"[a-z0-9_]{3,21}", candidate):
        return None

    return candidate


def load_subreddit_list() -> list[str]:
    if not SUBREDDIT_STORE_PATH.exists():
        return []

    try:
        data = json.loads(SUBREDDIT_STORE_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []

    if not isinstance(data, list):
        return []

    cleaned: list[str] = []
    for item in data:
        normalized = normalize_subreddit_input(str(item))
        if normalized and normalized not in cleaned:
            cleaned.append(normalized)
    return cleaned


def save_subreddit_list(subreddits: list[str]) -> None:
    unique_sorted = sorted(set(subreddits))
    SUBREDDIT_STORE_PATH.write_text(json.dumps(unique_sorted, indent=2), encoding="utf-8")


def is_valid_domain(value: str) -> bool:
    extracted = tldextract.extract(value)
    return bool(extracted.domain and extracted.suffix)


def handle_error(error_message: str) -> None:
    st.error(error_message)


def fetch_registrar_data(target_domain: str, protocol: str):
    if protocol == "RDAP":
        whoisit.bootstrap()
        return whoisit.domain(target_domain)
    return whois.whois(target_domain)


def extract_registrar_name(lookup_result) -> str:
    if not lookup_result:
        return "Unknown registrar"

    if isinstance(lookup_result, str):
        return lookup_result

    if isinstance(lookup_result, dict):
        for key in ("registrar", "registrarName", "name"):
            value = lookup_result.get(key)
            if value:
                return value if isinstance(value, str) else str(value)

        entities = lookup_result.get("entities", [])
        for entity in entities:
            roles = entity.get("roles", [])
            if "registrar" in roles:
                vcard = entity.get("vcardArray", [])
                if isinstance(vcard, list) and len(vcard) > 1:
                    for item in vcard[1]:
                        if item and item[0] == "fn" and len(item) >= 4:
                            return item[3]

        return str(lookup_result)

    registrar_attr = getattr(lookup_result, "registrar", None)
    if registrar_attr:
        return registrar_attr

    return str(lookup_result)


def truncate_text(value: str, limit: int = 2000) -> str:
    if not value:
        return ""
    value = value.strip()
    if len(value) <= limit:
        return value
    return f"{value[:limit]}..."


def ensure_subreddit_state() -> list[str]:
    if "tracked_subreddits" not in st.session_state:
        st.session_state["tracked_subreddits"] = load_subreddit_list()
    return st.session_state["tracked_subreddits"]


def init_reddit_client(creds: dict[str, str]):
    if not praw:
        raise RuntimeError("praw is not installed. Please run 'pip install praw'.")

    missing = [field for field in REDDIT_REQUIRED_FIELDS if not creds.get(field)]
    if missing:
        raise ValueError(f"Missing Reddit credentials: {', '.join(missing)}")

    return praw.Reddit(
        client_id=creds["client_id"],
        client_secret=creds["client_secret"],
        username=creds["username"],
        password=creds["password"],
        user_agent=creds["user_agent"],
        ratelimit_seconds=600,
    )


def fetch_subreddit_flair_templates(subreddit_name: str, creds: dict[str, str]) -> list[dict[str, str]]:
    reddit = init_reddit_client(creds)
    subreddit = reddit.subreddit(subreddit_name)
    templates = list(subreddit.flair.link_templates.user_selectable())
    formatted = []
    for template in templates:
        formatted.append(
            {
                "id": template.get("flair_template_id", ""),
                "text": template.get("flair_text", "") or "",
            }
        )
    return formatted


def build_per_subreddit_flair_map(subreddits: list[str]) -> dict[str, dict[str, str | None]]:
    flair_map: dict[str, dict[str, str | None]] = {}
    for name in subreddits:
        normalized = name.lower()
        text_key = f"per_flair_text_{normalized}"
        id_key = f"per_flair_id_{normalized}"
        env_text = os.getenv(f"REDDIT_FLAIR_TEXT_{normalized.upper()}", "")
        env_id = os.getenv(f"REDDIT_FLAIR_ID_{normalized.upper()}", "")
        text_source = st.session_state.get(text_key, env_text)
        id_source = st.session_state.get(id_key, env_id)
        text_value = (text_source or "").strip()
        id_value = (id_source or "").strip()
        if text_value or id_value:
            flair_map[normalized] = {
                "flair_text": text_value or None,
                "flair_id": id_value or None,
            }
    return flair_map


def extract_markdown_title(markdown_text: str) -> str:
    for line in markdown_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped.lstrip("# ").strip()
    return "BuildYour.Stream Blog Update"


def post_blog_to_reddit(
    title: str,
    body: str,
    subreddits: list[str],
    creds: dict[str, str],
    flair_text: str | None = None,
    flair_id: str | None = None,
    per_subreddit_flair: dict[str, dict[str, str | None]] | None = None,
) -> list[str]:
    reddit = init_reddit_client(creds)

    links: list[str] = []
    for subreddit_name in subreddits:
        subreddit = reddit.subreddit(subreddit_name)
        submit_kwargs = {"title": title, "selftext": body}

        flair_override = None
        if per_subreddit_flair:
            flair_override = per_subreddit_flair.get(subreddit_name.lower())

        final_flair_id = flair_override.get("flair_id") if flair_override else None
        final_flair_text = flair_override.get("flair_text") if flair_override else None

        final_flair_id = final_flair_id or flair_id
        final_flair_text = final_flair_text or flair_text

        if final_flair_id:
            submit_kwargs["flair_id"] = final_flair_id
        elif final_flair_text:
            submit_kwargs["flair_text"] = final_flair_text

        submission = subreddit.submit(**submit_kwargs)
        links.append(f"https://www.reddit.com{submission.permalink}")
    return links



# Streamlit app
st.title("TakedownGPT ⬇️🤖")

# Add 'How to Use' section to the sidebar
st.sidebar.header("How to Use 📝")
st.sidebar.markdown("""
1. Drop in your OpenRouter API key, pick the content type (takedown or blog), and choose the model you want OpenRouter to run.
2. For takedowns, enter the target domain, lookup preference, and reason details. For blogs, outline keywords, CTA, tone, and any Reddit auto-posting targets.
3. (Optional) Add your Reddit API credentials plus subreddit list so the finished blog can publish itself with the right flair.
4. Click **Generate**. The app handles WHOIS/RDAP lookups, DuckDuckGo context, and prompt engineering for you.
5. Copy or download the result—or let the Reddit auto-poster push it live—then send or share as needed.
""")

api_key_default = os.getenv("OPENROUTER_API_KEY", "")
api_key = st.sidebar.text_input(
    "Enter your OpenRouter API key:",
    value=api_key_default,
    type="password",
    help="Create a free API key on the [OpenRouter dashboard](https://openrouter.ai/keys)",
    key="openrouter_api_key",
)

# Add 'Model Selection' section to the sidebar
model_options = [
    "openrouter/auto",
    "openai/gpt-4o-mini",
    "anthropic/claude-3-haiku"
]
selected_model = st.sidebar.selectbox(
    "Select the OpenRouter-hosted model you would like to use:",
    model_options,
    help="Select from OpenRouter-hosted chat models"
)

# Add 'About' section to the sidebar
st.sidebar.header("About 🌐")
st.sidebar.markdown("""
Built for the BuildYour.Stream team, this control panel automates two critical workflows:
    - Rapid registrar takedown letters fueled by WHOIS/RDAP lookups and DuckDuckGo intelligence
    - High-converting marketing blogs that can syndicate straight to Reddit with flair-aware auto posting

Everything runs on OpenRouter models plus lightweight LangChain tools, so you keep full flexibility over credits, prompts, and delivery.
""")

# Content type selection
content_mode = st.sidebar.radio(
    "Select what you want to generate:",
    ("Takedown request", "Website blog"),
    index=0,
)

reddit_post_enabled = False
reddit_post_scope = "All saved subreddits"
reddit_selected_subreddit = None
tracked_subreddits: list[str] = []
reddit_credentials: dict[str, str] = {}
creds_ready = False

if content_mode == "Takedown request":
    st.subheader("Takedown Request Inputs")
    domain = st.text_input(
        "Enter the domain that is the subject of the takedown request:",
        help="e.g. 'example.com'",
    )
else:
    st.subheader("Website Blog Inputs")
    blog_max_tokens = st.slider(
        "Maximum tokens for blog generation",
        min_value=512,
        max_value=6000,
        value=1800,
        step=128,
        help="Lower this if you run into credit limits on OpenRouter.",
    )
    blog_keywords = st.text_area(
        "Keywords or must-mention features",
        value="Live sports streaming, ad monetization, fantasy sports, betting integration",
        help="Separate phrases with commas",
    )
    call_to_action = st.text_input(
        "Call to action",
        value="Book a BuildYour.Stream discovery call",
    )
    target_audience = st.text_input(
        "Target audience",
        value="Sports network executives, streaming leads, and betting partners",
    )
    blog_angle = st.text_area(
        "Primary angle or theme",
        value="Show how BuildYour.Stream bundles streaming, betting, and fantasy tech ahead of World Cup 2026.",
    )
    blog_tone = st.selectbox(
        "Preferred voice",
        options=[
            "Bold and visionary",
            "Data-driven and confident",
            "Conversational and energetic",
            "Executive brief",
        ],
        index=0,
    )
    length_options = [
        "Quick read (~600 words)",
        "Standard feature (~900 words)",
        "Deep dive (~1,200 words)",
    ]
    blog_length_pref = st.radio(
        "Preferred article length",
        options=length_options,
        index=1,
        horizontal=True,
    )
    blog_extra_notes = st.text_area(
        "Additional instructions (optional)",
        placeholder="Highlight the World Cup 2026 opportunity, mention mobile apps, etc.",
    )

    tracked_subreddits = ensure_subreddit_state()
    reddit_expander = st.expander("Reddit Auto-Posting 🔁")
    with reddit_expander:
        st.markdown("Manage your subreddit target list and optionally auto-post the finished blog to Reddit.")
        reddit_post_enabled = st.checkbox(
            "Post to Reddit after generating the blog",
            value=False,
        )
        flair_text_input = None
        flair_id_input = None
        if reddit_post_enabled:
            flair_text_input = st.text_input(
                "Optional flair text",
                placeholder="Required if the subreddit enforces flair",
                key="reddit_flair_text",
            )
            flair_id_input = st.text_input(
                "Optional flair ID",
                placeholder="Paste a flair template ID if the subreddit requires a specific flair",
                key="reddit_flair_id",
                help="Find template IDs with praw or via Reddit's API; leave blank if not needed.",
            )

        st.divider()
        st.markdown("**Reddit API Credentials** (required for auto-posting)")
        reddit_env_defaults = {
            "client_id": os.getenv("REDDIT_CLIENT_ID", ""),
            "client_secret": os.getenv("REDDIT_CLIENT_SECRET", ""),
            "username": os.getenv("REDDIT_USERNAME", ""),
            "password": os.getenv("REDDIT_PASSWORD", ""),
            "user_agent": os.getenv("REDDIT_USER_AGENT", ""),
            "flair_text": os.getenv("REDDIT_FLAIR_TEXT", ""),
            "flair_id": os.getenv("REDDIT_FLAIR_ID", ""),
        }

        reddit_credentials = {
            "client_id": st.text_input(
                "Client ID",
                value=reddit_env_defaults["client_id"],
                key="reddit_client_id",
                type="password",
            ),
            "client_secret": st.text_input(
                "Client Secret",
                value=reddit_env_defaults["client_secret"],
                key="reddit_client_secret",
                type="password",
            ),
            "username": st.text_input(
                "Reddit Username",
                value=reddit_env_defaults["username"],
                key="reddit_username",
            ),
            "password": st.text_input(
                "Reddit Password",
                value=reddit_env_defaults["password"],
                key="reddit_password",
                type="password",
            ),
            "user_agent": st.text_input(
                "User Agent",
                value=reddit_env_defaults["user_agent"],
                help="Example: buildyourstream-app by u/yourusername",
                key="reddit_user_agent",
            ),
        }

        flair_text_value = flair_text_input if flair_text_input is not None else reddit_env_defaults["flair_text"]
        flair_id_value = flair_id_input if flair_id_input is not None else reddit_env_defaults["flair_id"]
        reddit_credentials["flair_text"] = (flair_text_value or "").strip() or None
        reddit_credentials["flair_id"] = (flair_id_value or "").strip() or None
        creds_ready = all(reddit_credentials[field] for field in REDDIT_REQUIRED_FIELDS)

        st.divider()

        new_subreddit_value = st.text_input(
            "Add subreddit link or handle",
            placeholder="https://www.reddit.com/r/sportsbiz",
            key="subreddit_add_input",
        )
        add_col, remove_col = st.columns(2)
        with add_col:
            if st.button("Add Subreddit", key="add_subreddit_btn"):
                normalized = normalize_subreddit_input(new_subreddit_value)
                if not normalized:
                    st.warning("Enter a valid subreddit link or handle (e.g., r/sportsbiz).")
                elif normalized in tracked_subreddits:
                    st.info(f"r/{normalized} is already on the list.")
                else:
                    tracked_subreddits.append(normalized)
                    tracked_subreddits[:] = sorted(set(tracked_subreddits))
                    save_subreddit_list(tracked_subreddits)
                    st.success(f"Added r/{normalized} to the list.")
        with remove_col:
            selected_for_removal = st.multiselect(
                "Subreddits to remove",
                options=[f"r/{name}" for name in tracked_subreddits],
                key="subreddit_remove_picker",
            )
            if st.button("Remove Selected", key="remove_subreddit_btn"):
                if not selected_for_removal:
                    st.warning("Select at least one subreddit to remove.")
                else:
                    new_list = [
                        name
                        for name in tracked_subreddits
                        if f"r/{name}" not in selected_for_removal
                    ]
                    if len(new_list) != len(tracked_subreddits):
                        tracked_subreddits[:] = sorted(set(new_list))
                        save_subreddit_list(tracked_subreddits)
                        st.success("Removed the selected subreddits.")
                    else:
                        st.info("No changes made to the subreddit list.")

        if tracked_subreddits:
            reddit_post_scope = st.radio(
                "Where should the blog be posted?",
                ("All saved subreddits", "Choose a single subreddit"),
                horizontal=True,
                key="reddit_post_scope",
                disabled=not reddit_post_enabled,
            )
            if reddit_post_enabled and reddit_post_scope == "Choose a single subreddit":
                reddit_selected_subreddit = st.selectbox(
                    "Select subreddit",
                    options=[f"r/{name}" for name in tracked_subreddits],
                    key="reddit_single_target",
                )

            if reddit_post_enabled:
                with st.expander("Per-subreddit flair overrides (optional)", expanded=False):
                    if not creds_ready:
                        st.caption("Enter Reddit credentials above to auto-detect flair templates.")
                    else:
                        st.caption("Templates are fetched automatically once credentials are provided. Use Refresh if mods update flair options.")

                    for name in tracked_subreddits:
                        normalized = name.lower()
                        env_text = os.getenv(f"REDDIT_FLAIR_TEXT_{normalized.upper()}", "")
                        env_id = os.getenv(f"REDDIT_FLAIR_ID_{normalized.upper()}", "")
                        text_key = f"per_flair_text_{normalized}"
                        id_key = f"per_flair_id_{normalized}"
                        templates_key = f"flair_templates_{normalized}"
                        error_key = f"flair_error_{normalized}"

                        if text_key not in st.session_state:
                            st.session_state[text_key] = env_text
                        if id_key not in st.session_state:
                            st.session_state[id_key] = env_id

                        templates: list[dict[str, str]] = st.session_state.get(templates_key, [])
                        if creds_ready and templates_key not in st.session_state:
                            try:
                                templates = fetch_subreddit_flair_templates(name, reddit_credentials)
                                st.session_state[templates_key] = templates
                                st.session_state[error_key] = ""
                            except Exception as exc:
                                st.session_state[templates_key] = []
                                st.session_state[error_key] = str(exc)
                                templates = []

                        header_col, refresh_col = st.columns([4, 1])
                        with header_col:
                            st.markdown(f"**r/{name}**")
                        with refresh_col:
                            if creds_ready and st.button("Refresh", key=f"refresh_flairs_{normalized}"):
                                try:
                                    templates = fetch_subreddit_flair_templates(name, reddit_credentials)
                                    st.session_state[templates_key] = templates
                                    st.session_state[error_key] = ""
                                except Exception as exc:
                                    st.session_state[templates_key] = []
                                    st.session_state[error_key] = str(exc)
                                    templates = []

                        templates = st.session_state.get(templates_key, [])
                        error_message = st.session_state.get(error_key)
                        if error_message:
                            st.warning(f"r/{name}: {error_message}")

                        if creds_ready and templates:
                            option_prefix = "-- Select flair template --"
                            option_labels = [option_prefix]
                            for template in templates:
                                label = f"{template['text'] or '(no text)'} • {template['id'][:8]}"
                                option_labels.append(label)
                            selected_label = st.selectbox(
                                f"r/{name} flair template",
                                options=option_labels,
                                key=f"flair_template_choice_{normalized}",
                            )
                            if selected_label != option_prefix:
                                chosen_index = option_labels.index(selected_label) - 1
                                chosen_template = templates[chosen_index]
                                st.session_state[text_key] = chosen_template["text"] or ""
                                st.session_state[id_key] = chosen_template["id"] or ""

                        st.text_input(
                            "Flair text",
                            key=text_key,
                            placeholder="Free-form flair text",
                            help="Leave blank unless the community allows custom flair text.",
                        )
                        st.text_input(
                            "Flair template ID",
                            key=id_key,
                            placeholder="Paste a flair template ID",
                            help="Use when the subreddit enforces a specific flair template.",
                        )
        else:
            st.info("No saved subreddits yet. Add at least one to enable auto-posting.")

action_label = "Generate Takedown Request 📨" if content_mode == "Takedown request" else "Generate Blog Article ✍️"

if st.button(action_label):
    if not api_key:
        handle_error("Please provide an OpenRouter API key. 🔑")
    elif content_mode == "Takedown request" and not domain:
        handle_error("Please provide a domain name. 🌐")
    elif content_mode == "Takedown request" and not is_valid_domain(domain):
        handle_error("Please provide a valid domain name. 🌐")
    else:
        llm = ChatOpenAI(
            temperature=0.7,
            model=selected_model,
            openai_api_key=api_key,
            base_url=OPENROUTER_BASE_URL,
            default_headers=OPENROUTER_HEADERS,
            max_tokens=blog_max_tokens if content_mode == "Website blog" else 600,
        )

        if content_mode == "Takedown request":
            search = DuckDuckGoSearchRun()

            try:
                lookup_data = fetch_registrar_data(domain, selected_lookup)
            except Exception as exc:
                handle_error(f"Failed to perform {selected_lookup} lookup: {exc}")
                st.stop()

            registrar_name = extract_registrar_name(lookup_data)
            lookup_excerpt = truncate_text(str(lookup_data)) or "Lookup response unavailable"

            search_query = f"{registrar_name} abuse takedown contact email"
            try:
                search_results = search.run(search_query)
            except Exception as exc:
                search_results = f"DuckDuckGo search failed: {exc}"

            search_excerpt = truncate_text(search_results) or "No search context available"
            reason_text = (custom_reason or reason).strip()
            additional_text = additional_info.strip() if additional_info else "Not provided"

            prompt = f"""
You are TakedownGPT, an assistant that prepares takedown request drafts.

Domain: {domain}
Registrar lookup protocol: {selected_lookup}
Registrar best guess: {registrar_name}
Registrar lookup details:
{lookup_excerpt}

DuckDuckGo search summary (query: {search_query}):
{search_excerpt}

Takedown reason: {reason_text}
Additional supporting information: {additional_text}

Instructions:
1. If the lookup or search data clearly states a registrar email, use it.
2. If no email is available, output [not found] for the email line but still craft the rest of the response.
3. Draft a professional email that references the domain, registrar, and reason. Mention additional info when useful.
4. Respond in **exactly** this format (no extra commentary):

  - Registrar name: [registrar]
  - Email address for takedown requests: [registrar_email]
  - Email subject: [subject]
  - Email body: [body]

Ensure the body uses paragraph breaks, includes a clear call to action, and remains concise.
"""

            try:
                with st.spinner("Processing your request... ⏳"):
                    llm_response = llm.invoke(prompt)
            except Exception as exc:
                handle_error(f"Unable to generate the takedown request: {exc}")
                st.stop()

            response_text = getattr(llm_response, "content", str(llm_response))
            st.code(response_text, language="text")

            filename = f"{domain}_takedown_request.txt"
            st.download_button(
                label="Download Takedown Request 📥",
                data=response_text.encode("utf-8"),
                file_name=filename,
                mime="text/plain",
            )
        else:
            profile_text = load_site_profile()
            if not profile_text:
                handle_error("stream.md was not found. Please add the company profile file to the project root.")
                st.stop()

            profile_excerpt = truncate_text(profile_text, limit=6000)
            length_targets = {
                "Quick read (~600 words)": "about 600 words",
                "Standard feature (~900 words)": "about 900 words",
                "Deep dive (~1,200 words)": "about 1,200 words",
            }
            desired_length = length_targets.get(blog_length_pref, "about 900 words")
            keywords_text = blog_keywords.strip() if blog_keywords else "Use your judgment"
            extra_notes = blog_extra_notes.strip() if blog_extra_notes else "No extra constraints"
            focus_text = blog_angle.strip() if blog_angle else "Spotlight BuildYour.Stream's full solution stack"

            prompt = f"""
You are a senior marketing copywriter for BuildYour.Stream.

Company dossier (source: stream.md):
---
{profile_excerpt}
---

Write a blog article for {target_audience} that focuses on: {focus_text}.

Tone: {blog_tone}
Desired length: {desired_length}
Keywords / must-mention themes: {keywords_text}
Call to action: {call_to_action}
Additional instructions: {extra_notes}

Requirements:
- Produce polished Markdown.
- Start with an H1 title followed by a compelling hook paragraph.
- Use descriptive H2/H3 headings for each major solution area (streaming platform, monetization, World Cup 2026 packages, mobile apps, fantasy, betting, integrations).
- Include at least one bullet list of concrete features or benefits.
- Reference relevant data points from the dossier when persuasive.
- End with a strong CTA paragraph explicitly inviting readers to engage with BuildYour.Stream.
"""

            try:
                with st.spinner("Drafting your blog... ✍️"):
                    llm_response = llm.invoke(prompt)
            except Exception as exc:
                handle_error(f"Unable to generate the blog article: {exc}")
                st.stop()

            response_text = getattr(llm_response, "content", str(llm_response))
            st.markdown(response_text)

            reddit_links: list[str] = []
            if reddit_post_enabled:
                if not tracked_subreddits:
                    handle_error("No saved subreddits available for posting. Add at least one subreddit.")
                else:
                    if reddit_post_scope == "Choose a single subreddit":
                        if not reddit_selected_subreddit:
                            handle_error("Select a subreddit to post to or switch to 'All saved subreddits'.")
                        else:
                            target_subreddits = [reddit_selected_subreddit.split("/", 1)[1]]
                    else:
                        target_subreddits = tracked_subreddits

                    if reddit_post_scope != "Choose a single subreddit" or reddit_selected_subreddit:
                        try:
                            blog_title = extract_markdown_title(response_text)
                            per_flair_map = build_per_subreddit_flair_map(target_subreddits)
                            reddit_links = post_blog_to_reddit(
                                title=blog_title,
                                body=response_text,
                                subreddits=target_subreddits,
                                creds=reddit_credentials,
                                flair_text=reddit_credentials.get("flair_text"),
                                flair_id=reddit_credentials.get("flair_id"),
                                per_subreddit_flair=per_flair_map,
                            )
                            st.success(
                                "Reddit posts created:\n" +
                                "\n".join(
                                    f"• r/{name} → {link}"
                                    for name, link in zip(target_subreddits, reddit_links)
                                )
                            )
                        except Exception as exc:
                            handle_error(f"Reddit posting failed: {exc}")

            filename = "buildyourstream_blog.md"
            st.download_button(
                label="Download Blog Post 📥",
                data=response_text.encode("utf-8"),
                file_name=filename,
                mime="text/markdown",
            )