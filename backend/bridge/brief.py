"""Read-only brief from the same indexed sources and ideas as Neural Core."""
import asyncio
from collections import Counter
from contextlib import closing
from pathlib import Path
import re
import os
import sqlite3

from knowledge.store import retention, source_id

# Match whole requests so a request to edit, search or summarize a specific file
# continues through normal routing.
def intent(text):
    s = " ".join(re.sub(r"[.,?!:;]+", " ", text.casefold().replace("&"," and ")).split())
    s = re.sub(r"^(?:hey |hi |lena |please |can you |could you |would you |i want you to )+", "", s)
    s = re.sub(r"^(?:summari[sz]e (?:for me )?|recap |brief me on ||give me (?:a |an |your )?(?:brief |quick )?(?:summary|overview) of |show me |list |tell me about |what(?:'s| is| are) )", "", s)
    s = re.sub(r"\b(?:your|my|the|all|current|latest|saved|indexed|available|please|new|local|and|of|summary|overview)\b"," ",s)
    s = " ".join(s.split())
    if s in ("what do you know","what have you learned","what did you learn"):
        return True,False
    if s in ("what ideas do you have","what insights do you have","what have you discovered"):
        return False,True
    nouns = s.split()
    if not nouns or set(nouns)-{"knowledge","base","ideas","insights","discoveries","suggestions"}:
        return None
    knowledge = "knowledge" in nouns
    ideas = bool(set(nouns)&{"ideas","insights","discoveries","suggestions"})
    return (knowledge,ideas) if knowledge or ideas else None


IGNORE = set("""about above after also always another before being below between build using should these those their there which where while other could would without within under only first following return false true default string function example import class version source license licensed copyright author authors rights reserved software reference provided permission governed found redistribution notice disclaimer distributed warranty style limitations conditions warranties express specific implied shall means copies including written either terms documentation github https http master please changes description support utils changelog bower repository homepage dependencies package index component components files include value values object method methods error directory options implementation created licensefile developers google contributors this year binary name file based lang format public private local arguments required containing system program anyone modify original documentation readme available pythonfile contained unless subject licenses holder holders permitted liability purpose products""".split())


def overview(data):
    root = data/"knowledge"
    path = root/"knowledge.db"
    if not path.exists():
        return "Knowledge\nNo documents are indexed yet. Add a folder in Neural Core → Knowledge."
    preferences = retention(root)
    kinds,topics = Counter(),Counter()
    files = []
    unverified = count = skipped = 0
    suffix = "?mode=ro" if path.with_name("knowledge.db-wal").exists() else "?mode=ro&immutable=1"
    with closing(sqlite3.connect(path.resolve().as_uri()+suffix,uri=True,timeout=2)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        watched = db.execute("SELECT 1 FROM sqlite_master WHERE name='watched'").fetchone()
        inactive = {r[0] for r in db.execute("SELECT path FROM watched WHERE active=0")} if watched else set()
        query = """SELECT s.path,s.hash,max(c.flagged),max(c.status='assumed'),
                   min(c.status='outdated'),min(CASE WHEN c.status!='outdated' THEN s.position END)
                   FROM sources s JOIN chunks c ON c.id=s.chunk GROUP BY s.path"""
        for name,version,flag,assumed,old,pos in db.execute(query):
            if flag or old or name in inactive or preferences.get(source_id(name,version))=="discard":
                skipped+=1
                continue
            count+=1
            unverified+=bool(assumed)
            file=Path(name)
            kinds[file.suffix.lower().lstrip(".") or "other"]+=1
            sample=db.execute("""SELECT substr(c.text,1,1800) FROM sources s JOIN chunks c ON c.id=s.chunk
                              WHERE s.path=? AND s.position=?""",(name,pos)).fetchone()
            text = re.sub(r"(?im)^.*(?:license|all rights reserved|copyright|https?://|redistribution).*$","",sample[0] if sample else "")
            words = set(re.findall(r"\b[a-z]{5,20}\b",re.sub(r"[_-]"," ",file.stem+" "+text).lower()))-IGNORE
            topics.update(sorted(words))
            files.append((file,words))
    if not count:
        return "Knowledge\nNo current sources are available for this summary."
    lines=["Knowledge", f"I found {count:,} current sources. {unverified:,} are unverified references.",
           "Most common formats: "+", ".join(f"{kind.upper()} ({n:,})" for kind,n in kinds.most_common(5))+"."]
    try:
        common = Path(os.path.commonpath([str(p.parent) for p,_ in files]))
    except ValueError:
        common = None
    groups = {}
    for p,words in files:
        relative = p.relative_to(common) if common is not None else p
        label = relative.parts[0] if len(relative.parts)>1 else p.parent.name or "Top level"
        groups.setdefault(label,[]).append((p,words))
    for label,items in sorted(groups.items(), key=lambda g:(-len(g[1]),g[0]))[:4]:
        counts=Counter(w for _,words in items for w in sorted(words))
        top=[word for word,n in counts.most_common(4) if n>=2]
        if top and len(items)>=3:
            lines.append(f"• {label} ({len(items):,} files) — common topics: "+", ".join(top)+".")
    ranked=[(word,n) for word,n in topics.most_common(8) if n>=min(count,2)]
    if ranked and len(lines)==3:
        lines.append("Recurring terms in filenames and opening passages: "+", ".join(f"{word} ({n} sources)" for word,n in ranked[:5])+".")
    if skipped:
        lines.append(f"I excluded {skipped:,} discarded, flagged or inactive sources.")
    if count>=20 and max(map(len,groups.values()))>count/2:
        label=max(groups,key=lambda k:len(groups[k]))
        lines.append(f"{len(groups[label])/count:.0%} of this index is in {label}. Its contents will dominate broad searches.")
    return "\n".join(lines)


def ideas(core):
    panel=core.insights.panel()
    current=panel["rows"]
    reviewed=panel["saved"]
    lines=["Ideas",f"{len(current)} new and {len(reviewed)} reviewed."]
    for item in (current+reviewed)[:5]:
        prefix="" if item["status"]=="New" else " ("+item["status"]+")"
        lines.append("• "+item["title"]+prefix+" — "+item["detail"])
    if not current and not reviewed:
        lines.append("There are no current suggestions. Discovery is "+core.watch.discovery_panel()[1]+".")
    return "\n".join(lines)


async def brief(bot,registry,which,note):
    core=getattr(bot,"hud",None)
    if core is None:
        from .snapshots import Snapshots
        core=Snapshots(bot,registry)
    results=[]
    for wanted,source,func,arg in ((which[0],"knowledge_summary",overview,core.data),
                                    (which[1],"insights_summary",ideas,core)):
        if wanted:
            try:
                results.append(await asyncio.to_thread(func,arg))
                note(source)
            except (ValueError,KeyError,OSError,sqlite3.Error,TypeError):
                note(source,"error")
                results.append("I couldn't read "+source.split("_")[0]+" right now. Check Neural Core.")
    return "\n\n".join(results)
