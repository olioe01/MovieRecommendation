"""Sötét, Netflix-ihletésű megjelenés (CSS)."""
from __future__ import annotations

import streamlit as st

ACCENT = "#E50914"

CSS = f"""
<style>
:root {{
  --accent: {ACCENT};
  --bg: #141414;
  --card: #1c1c1c;
  --card-hover: #262626;
  --muted: #a3a3a3;
  --text: #f0efec;
}}
.block-container {{ padding-top: 1.6rem; padding-bottom: 3rem; max-width: 1500px; }}
h1, h2, h3 {{ letter-spacing: -0.01em; }}
h1 {{ font-weight: 800; }}
[data-testid="stSidebar"] {{ background: #0b0b0b; border-right: 1px solid #222; }}
.app-logo {{ font-size: 1.7rem; font-weight: 900; color: var(--accent); letter-spacing: .02em; margin-bottom: .2rem; }}
.app-sub {{ color: var(--muted); font-size: .8rem; margin-bottom: 1rem; }}

/* Vízszintesen görgethető filmsorok: a sor konténere st-key-hrow_* osztályt kap */
div[class*="st-key-hrow_"] [data-testid="stHorizontalBlock"] {{
  flex-wrap: nowrap !important; overflow-x: auto; overflow-y: hidden;
  padding-bottom: .6rem; scroll-snap-type: x proximity; gap: .8rem;
}}
div[class*="st-key-hrow_"] [data-testid="stColumn"] {{
  flex: 0 0 172px !important; min-width: 172px !important; width: 172px !important; scroll-snap-align: start;
}}
div[class*="st-key-hrow_"] [data-testid="stHorizontalBlock"]::-webkit-scrollbar {{ height: 8px; }}
div[class*="st-key-hrow_"] [data-testid="stHorizontalBlock"]::-webkit-scrollbar-thumb {{ background: #333; border-radius: 4px; }}

.row-title {{ font-size: 1.25rem; font-weight: 700; margin: 1.2rem 0 .4rem 0; }}

.poster-card {{ position: relative; border-radius: 6px; overflow: hidden; background: var(--card);
  transition: transform .18s ease, box-shadow .18s ease; }}
.poster-card:hover {{ transform: scale(1.035); box-shadow: 0 8px 24px rgba(0,0,0,.6); }}
.poster-card img {{ width: 100%; aspect-ratio: 2/3; object-fit: cover; display: block; }}
.score-badge {{ position: absolute; top: 6px; right: 6px; background: rgba(0,0,0,.78); color: #fff;
  border: 1px solid var(--accent); border-radius: 4px; font-size: .72rem; font-weight: 700; padding: 1px 6px; }}
.status-badge {{ position: absolute; top: 6px; left: 6px; background: rgba(0,0,0,.78); color: #fff;
  border-radius: 4px; font-size: .7rem; padding: 1px 5px; }}
.kind-badge {{ position: absolute; bottom: 6px; left: 6px; background: rgba(0,0,0,.8); color: #fff;
  border-left: 3px solid var(--accent); font-size: .62rem; font-weight: 700; letter-spacing: .06em; padding: 1px 6px; }}

/* Sorozatrészek hőtérképe (évadok oszlopokban, részek sorokban) */
.ep-wrap {{ overflow-x: auto; padding-bottom: .4rem; }}
.ep-grid {{ border-collapse: separate; border-spacing: 5px; margin: 0 auto 0 0; }}
.ep-grid th {{ color: var(--muted); font-weight: 500; font-size: .72rem; text-align: center; padding: 0 2px; }}
.ep-grid td.ep-cell {{ width: 58px; min-width: 58px; height: 34px; border-radius: 5px; text-align: center;
  font-weight: 700; font-size: .95rem; color: #111; position: relative; border: 2px solid transparent; }}
.ep-grid td.ep-none {{ background: transparent; }}
.ep-grid td.ep-unaired {{ background: #2a2a2a; color: #777; font-weight: 500; font-size: .7rem; }}
.ep-grid td.ep-seen {{ border-color: #fff; box-shadow: 0 0 0 1px #000 inset; }}
.ep-grid td.ep-seen::after {{ content: "✓"; position: absolute; top: -2px; right: 3px; font-size: .62rem; color: #fff;
  text-shadow: 0 0 2px #000; }}
.ep-grid td.ep-next {{ border: 2px dashed var(--accent); }}
.ep-grid td.ep-unseen {{ opacity: .55; }}
.ep-legend {{ color: var(--muted); font-size: .76rem; margin: .2rem 0 .6rem 0; }}

.card-title {{ font-weight: 650; font-size: .86rem; line-height: 1.15rem; margin-top: .35rem;
  overflow: hidden; text-overflow: ellipsis; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  min-height: 2.3rem; }}
.card-meta {{ color: var(--muted); font-size: .74rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}

.detail-title {{ font-size: 1.5rem; font-weight: 800; margin-bottom: .1rem; }}
.detail-meta {{ color: var(--muted); font-size: .9rem; margin-bottom: .5rem; }}
.chip {{ display: inline-block; background: #2a2a2a; color: #e5e5e5; border-radius: 12px; padding: 1px 10px;
  margin: 0 4px 4px 0; font-size: .76rem; }}
.chip-verified {{ border: 1px solid #3987e5; }}
.chip-estimated {{ border: 1px dashed #8a8a8a; color: #c3c2b7; }}
.score-big {{ font-size: 1.6rem; font-weight: 800; color: #fff; }}
.score-note {{ color: var(--muted); font-size: .72rem; }}
.reason {{ margin: .15rem 0; font-size: .9rem; }}
.warning-line {{ color: #f0b46a; font-size: .86rem; }}
.hero {{ background: linear-gradient(90deg, rgba(229,9,20,.22), rgba(20,20,20,0)); border-radius: 10px;
  padding: 1.1rem 1.4rem; margin-bottom: 1rem; }}
.hero h1 {{ margin: 0; font-size: 2rem; }}
.hero p {{ color: #d4d4d4; margin: .2rem 0 0 0; }}
.stButton button {{ border-radius: 4px; }}
div[data-testid="stPopover"] button {{ width: 100%; }}
.member-line {{ font-size: .86rem; margin: .1rem 0; }}
.app-version {{ position: fixed; right: 10px; bottom: 6px; z-index: 999990; pointer-events: none;
  color: var(--muted); opacity: .6; font-size: .68rem; letter-spacing: .03em; }}

@media (max-width: 640px) {{
  div[class*="st-key-hrow_"] [data-testid="stColumn"] {{ flex: 0 0 140px !important; min-width: 140px !important; width: 140px !important; }}
  .hero h1 {{ font-size: 1.5rem; }}
}}
</style>
"""


def inject_css() -> None:
    st.markdown(CSS, unsafe_allow_html=True)
