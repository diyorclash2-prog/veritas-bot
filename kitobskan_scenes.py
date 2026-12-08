"""Page motifs chosen locally from OCR text, without changing the original scan."""
import re

MOTIFS = {
    "mountain": ((.27,.43,.43), "mountain mountains tog choqqi valley snow qor гора горы снег"),
    "water": ((.21,.48,.66), "daryo dengiz ummon suv qirg river sea ocean lake waves река море озеро"),
    "forest": ((.27,.54,.36), "ormon daraxt bog dala forest tree garden jungle лес дерево сад"),
    "city": ((.47,.45,.66), "shahar saroy qasr kocha qal a city street palace castle город дворец улица"),
    "desert": ((.74,.51,.29), "chol sahro qum karvon desert sand caravan пустыня песок"),
    "night": ((.32,.37,.65), "tun yulduz osmon night stars moon ночь звезды луна"),
    "school": ((.32,.47,.59), "maktab dars sinf kitob school lesson classroom книга школа урок"),
}


def scene_for(text):
    words=re.findall(r"[^\W_]+",re.sub(r"['’‘ʻʼ`]", "",text.casefold()))
    scores={scene:sum(any(word.startswith(term) for term in hints.split() if len(term)>=3) for word in words)
            for scene,(_,hints) in MOTIFS.items()}
    picked=max(scores,key=scores.get)
    return picked if scores[picked] else "neutral"


def draw_scene(page, base, scene):
    accent=MOTIFS.get(scene,((.55,.50,.46),""))[0]
    tint=tuple(.86*x+.14*y for x,y in zip(base,accent))
    page.draw_rect(page.rect,color=None,fill=tint)
    if scene=="neutral":
        page.draw_line((35,807),(560,807),color=accent,width=.6,stroke_opacity=.35)
        return
    for x in range(25,580,42):
        if scene=="night":
            page.draw_circle((x,809+x%11),1.5+x%3/2,color=None,fill=accent,fill_opacity=.50)
        elif scene=="water":
            page.draw_bezier((x,814),(x+10,802),(x+23,826),(x+33,813),color=accent,width=1.5,stroke_opacity=.55)
        elif scene in ("city","school"):
            for col in range(3):
                height=9+(x+col*7)%19
                page.draw_rect((x+col*9,827-height,x+col*9+6,827),color=None,fill=accent,fill_opacity=.40)
        else:
            height=9+x%15
            page.draw_polyline([(x,827),(x+14,827-height),(x+29,827),(x,827)],
                               color=None,fill=accent,fill_opacity=.42)
