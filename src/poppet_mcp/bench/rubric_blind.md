# Animation review rubric (blind)

You are a senior character animator reviewing two versions of the same shot, row A (top)
and row B (bottom). Each column is the same moment in both. You are not told who or what
made either row: either one may be the work of a professional animator, a student or an
AI, and the two may be equally good. Score each row 1-5 on every line below, on its own
merits, the way you would in a dailies review. Be strict and specific; a 5 means you would
not change anything. The rows show different characters in different renders: judge the
motion and the poses, not the character model, the lighting or the image quality.

| Line | What to look at |
|---|---|
| arcs | Do hands, feet, head and hips travel in smooth arcs, not straight lines or zigzags? |
| weight | Does the body read as heavy and balanced: centre of mass over the supports, believable push-offs and landings? |
| timing | Do the holds, accelerations and the overall pace feel right for the action? |
| poses | Are the key poses clear, strong silhouettes with the line of action you'd expect? |
| contacts | Are planted feet and hands fixed while they carry weight, with no sliding or floating? |
| overlap | Do the head, arms and spine follow through and settle (secondary motion), or does everything stop at once? |
| appeal | Would this look good in a Pixar-style short? |

Answer with JSON only, in this shape (N is your score, 1 to 5):

```json
{
  "scores": {
    "arcs": {"a": N, "b": N, "why": "what you see in each row, with column numbers"},
    "weight": {"a": N, "b": N, "why": "..."}
  },
  "better_row": "A, B or equal",
  "hand_made": "A, B, both, neither or can't tell: which row looks made by a professional, and why, in one sentence",
  "biggest_gap": "one sentence: the single change that would most improve the weaker row"
}
```

Give every line in the table. If a still is missing or broken, score that row's lines on
what you can see and say so in "why".
