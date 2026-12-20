"""Deterministic generator for realistic synthetic Hebrew enterprise documents.

Generates 500–2,000 synthetic organizational Hebrew documents for local RAG
embedding benchmarks (intfloat/multilingual-e5-small). All records are strictly
synthetic and tagged `synthetic: true`.
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

DEPARTMENTS = [
    ("אבטחת מידע וסייבר", "SEC"),
    ("תפעול ולוגיסטיקה", "OPS"),
    ("הנדסת תוכנה ונתונים", "ENG"),
    ("משאבי אנוש וציות", "HR"),
    ("רכש והתקשרויות ספקים", "PROC"),
    ("תשתיות IT ומרכזי נתונים", "IT"),
]

TOPICS_BY_DEPT = {
    "SEC": [
        "בקרת גישה מבוססת תפקידים (RBAC) בתחנות קצה ארגוניות",
        "מדיניות הצפנת דיסקים מקומית בסביבות מנותקות רשת",
        "נוהל תגובה לאירוע אבטחה והשבתת חירום של תהליכי עיבוד",
        "ביקורת יומני פעילות ומניעת דלף מידע ממאגרי מסמכים",
        "הפרדת רשתות ניהול וגישת VPN מוצפנת למעבדת שרתים",
    ],
    "OPS": [
        "אופטימיזציה של לוחות משלוחים בין מחסנים אזוריים בשעות לילה",
        "ניתוח צריכת אנרגיה במרכזי הפצה ובמתחמי משרדים",
        "הבטחת רציפות תפעולית בעת עומסי קצה עונתיים",
        "בקרת איכות מלאי ותחזוקה מונעת של ציוד מדידה",
        "קיצור זמני תגובה בתהליכי שרשרת אספקה מרובי אתרים",
    ],
    "ENG": [
        "ארכיטקטורת עיבוד מבוזר להפקת וקטורי Embeddings על תחנות CPU",
        "מנגנון הפסקה מהירה מתחת לשנייה בעת חזרת משתמש לעמדה",
        "ניהול תורים מבוסס חלוקה למקטעים קטנים והתאוששות מתקלות",
        "בדיקות ביצועים למודלי שפה עבריים מקומיים בפורמט ONNX",
        "ניטור טלמטריה חי באמצעות WebSocket ומסד נתונים מקומי",
    ],
    "HR": [
        "מדיניות עבודה היברידית וניהול שעות פעילות של תחנות עבודה",
        "הנחיות פרטיות עובדים והפרדה מוחלטת בין קבצים אישיים לעיבוד מבוזר",
        "תוכנית הכשרה לצוותי תמיכה ותפעול במערכות בינה מלאכותית ארגוניות",
        "נוהל קליטת עובדים חדשים והקצאת ציוד מחשוב ירוק",
        "סקר שביעות רצון פנים-ארגוני ומניעת הפרעות בזמן עבודה",
    ],
    "PROC": [
        "ניתוח עלות-תועלת של ניצול משאבי מחשוב קיימים מול רכש שרתי GPU",
        "הסכמי רמת שירות (SLA) עם ספקי תחזוקת חומרה ושרתים",
        "השוואת תעריפי חשמל ותחזיות חיסכון שנתי באלפי תחנות קצה",
        "מדיניות הארכת חיי שירות לתחנות עבודה באמצעות ניהול צריכת חשמל",
        "בקרת תקציב רבעונית לפרויקטי תשתיות ואוטומציה",
    ],
    "IT": [
        "פריסת אשכול שרתים וירטואליים על גבי VMware ESXi ברשת פנימית",
        "הגדרת שירותי systemd לניטור עמדות קצה ואיסוף מדדי CPU וזיכרון",
        "מדיניות מצבי שינה אוטומטיים לעמדות לא פעילות בסופי שבוע ובלילות",
        "ניהול קיבולת אחסון, זיכרון ומעבד בסביבת מכולות Docker מבודדות",
        "הגנה על עמדות שליטה ובקרה קריטיות מפני כיבוי או העמסה",
    ],
}

ACTIONS = [
    "הוגדרו ספי בקרה דטרמיניסטיים לניטור רציף ולמניעת חריגה ממגבלת ההספק הארגונית.",
    "נקבע כי כל פעולה אוטומטית חייבת לעבור אימות מול מנוע המדיניות ולהירשם ביומן ביקורת בלתי ניתן לשינוי.",
    "הומלץ לתעדף תחנות בעלות יחס מסמכים לוואט-שעה גבוה ולהעביר תחנות ישנות ולא יעילות למצב חיסכון בחשמל.",
    "במקרה של חזרת משתמש פעיל לעמדה, העיבוד מופסק תוך פחות משנייה אחת והמקטע מוחזר לתור המרכזי ללא אובדן מידע.",
    "הדוח כולל השוואה כמותית בין עבודה ללא ניהול, אוטומציה מבוססת חוקים קבועים וניהול אוטונומי מבוסס סוכן בינה מלאכותית.",
    "הנתונים מבוססים על מסמכים סינתטיים ומדידות מעבדה מבוקרות, ללא שימוש בשירותי ענן חיצוניים.",
]

REGIONS = ["מרכז", "צפון", "דרום", "ירושלים", "שפלה", "חיפה"]
QUARTERS = ["Q1-2026", "Q2-2026", "Q3-2026", "Q4-2026"]


def generate_documents(count: int = 500, seed: int = 42) -> list[dict]:
    """Generate `count` deterministic synthetic Hebrew enterprise documents."""
    rng = random.Random(seed)  # noqa: S311 - deterministic synthetic document fixture generation
    docs: list[dict] = []

    for idx in range(1, count + 1):
        dept_he, dept_code = DEPARTMENTS[(idx - 1) % len(DEPARTMENTS)]
        topics = TOPICS_BY_DEPT[dept_code]
        topic = topics[rng.randrange(len(topics))]
        action_a = ACTIONS[rng.randrange(len(ACTIONS))]
        action_b = ACTIONS[(rng.randrange(len(ACTIONS)) + 1) % len(ACTIONS)]
        region = REGIONS[rng.randrange(len(REGIONS))]
        quarter = QUARTERS[rng.randrange(len(QUARTERS))]
        target_pct = rng.randint(18, 46)
        sla_minutes = rng.choice([15, 30, 45, 60, 90])

        doc_id = f"DOC-{idx:04d}"
        title = f"{topic} — מחוז {region} ({quarter})"
        content = (
            f"מסמך פנימי סינתטי {doc_id} | חטיבה: {dept_he} | תקופה: {quarter} | אזור: {region}. "
            f"נושא: {topic}. "
            f"תקציר מנהלים: במסגרת תכנית ההתייעלות הארגונית נבחנה יעד הפחתת בזבוז אנרגיה של {target_pct}% "
            f"תוך עמידה ביעד זמן השלמה של {sla_minutes} דקות לכל מחזור עיבוד. "
            f"{action_a} {action_b}"
        )

        docs.append(
            {
                "doc_id": doc_id,
                "index": idx - 1,
                "department": dept_he,
                "department_code": dept_code,
                "quarter": quarter,
                "region": region,
                "title": title,
                "content": content,
                "synthetic": True,
            }
        )
    return docs


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic Hebrew enterprise corpus.")
    parser.add_argument("--count", type=int, default=500, help="Number of documents (500–2000).")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parent / "synthetic_docs.json",
        help="Output JSON path.",
    )
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed.")
    args = parser.parse_args()

    count = max(10, min(5000, args.count))
    docs = generate_documents(count=count, seed=args.seed)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(docs, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Generated {len(docs)} synthetic Hebrew documents -> {args.output}")


if __name__ == "__main__":
    main()
