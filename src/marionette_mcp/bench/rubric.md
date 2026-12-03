# Animation review rubric

You are a senior character animator reviewing two versions of the same shot: the top row
was made by hand by a professional animator (a Cascadeur tutorial), the bottom row by an
AI. Each column is the same moment in both. Score each row 1-5 on every line below, the
way you would in a dailies review. Be strict and specific; a 5 means you would not change
anything.

| Line | What to look at |
|---|---|
| arcs | Do hands, feet, head and hips travel in smooth arcs, not straight lines or zigzags? |
| weight | Does the body read as heavy and balanced: centre of mass over the supports, believable push-offs and landings? |
| timing | Do the holds, accelerations and the overall pace feel right for the action? |
| poses | Are the key poses clear, strong silhouettes with the line of action you'd expect? |
| contacts | Are planted feet and hands fixed while they carry weight, with no sliding or floating? |
| overlap | Do the head, arms and spine follow through and settle (secondary motion), or does everything stop at once? |
| appeal | Would this look good in a Pixar-style short? |

Answer with JSON only:

```json
{
  "scores": {
    "arcs": {"tutorial": 5, "ai": 3, "why": "AI's right hand moves in a straight line in 3-5"},
    "weight": {"tutorial": 5, "ai": 2, "why": "..."}
  },
  "biggest_gap": "one sentence: the single change that would most improve the AI row",
  "could_you_tell": "which row looks hand-made and why, in one sentence"
}
```

Give every line in the table. If a column's AI frame is missing or broken, score that
row's lines on what you can see and say so in "why".
