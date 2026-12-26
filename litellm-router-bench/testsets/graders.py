"""统一测试集判分器（供 mock 链路核对与将来 live 复用）。

grade(row, content) -> {"graded": bool, "correct": bool|None, "extracted": str, "detail": str}
判分口径见《统一路由测试集与评测方案》3.4：
  mcq_letter : 提取选项字母，与 answer.accept 比较（不区分大小写）
  numeric    : 提取数值，与 answer.value 容差比较
  exact      : 归一化字符串（trim + 小写 + 压缩空白）精确比较
  math_expr  : 去空白后字符串精确比较（仅 mock 链路核对；真正数学等值需 sympy）
  none       : 不判分
"""
import re

_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")
_LETTER_RE = re.compile(r"\b([A-J])\b")


def _norm(s):
    return " ".join(str(s).strip().split())


def grade(row, content):
    g = (row.get("grader") or {}).get("type", "none")
    ans = row.get("answer") or {}
    text = str(content or "")
    if g == "none":
        return {"graded": False, "correct": None, "extracted": "", "detail": "no grader"}

    if g == "mcq_letter":
        accept = {str(x).upper() for x in (ans.get("accept") or ([ans.get("letter")] if ans.get("letter") else []))}
        extracted = ""
        letters = _LETTER_RE.findall(text.upper())
        if letters:
            extracted = letters[0]
        elif text.strip():
            m = re.search(r"(?:answer|答案)\s*[:：]?\s*([A-Ja-j])", text, re.I)
            if m:
                extracted = m.group(1).upper()
        ok = bool(extracted) and extracted in accept
        return {"graded": True, "correct": ok, "extracted": extracted,
                "detail": f"accept={sorted(accept)}"}

    if g == "numeric":
        target = ans.get("value")
        tol = float(((row.get("grader") or {}).get("spec") or {}).get("tolerance", 1e-6))
        m = _NUM_RE.search(text.replace(",", ""))
        extracted = m.group(0) if m else ""
        if not extracted or target is None:
            return {"graded": True, "correct": False, "extracted": extracted, "detail": "no number/target"}
        try:
            ok = abs(float(extracted) - float(target)) <= tol
        except Exception:
            ok = False
        return {"graded": True, "correct": ok, "extracted": extracted, "detail": f"target={target}"}

    if g == "exact":
        target = ans.get("value")
        acc = [a for a in (ans.get("accept") or ([target] if target is not None else [])) if a is not None]
        accn = {_norm(a).lower() for a in acc}
        extracted = _norm(text)
        ok = extracted.lower() in accn or _norm(text.lower()) in accn
        if not ok:
            # 兼容 "Answer: X" 形式
            m = re.search(r"(?:answer|答案)\s*[:：]?\s*(.+)$", text, re.I | re.M)
            if m:
                tail = _norm(m.group(1)).lower()
                ok = tail in accn
                if ok:
                    extracted = m.group(1).strip()
        return {"graded": True, "correct": ok, "extracted": extracted, "detail": f"accept={sorted(accn)}"}

    if g == "math_expr":
        target = str(ans.get("value") or "")
        a = re.sub(r"\s+", "", target)
        b = re.sub(r"\s+", "", text)
        ok = bool(a) and a == b
        return {"graded": True, "correct": ok, "extracted": text.strip()[:80], "detail": "string-equality(Math) "}

    return {"graded": False, "correct": None, "extracted": "", "detail": f"unknown grader {g}"}


if __name__ == "__main__":
    import json
    import sys

    for line in sys.stdin:
        if not line.strip():
            continue
        row = json.loads(line)
        print(grade(row, row.get("content", "")))
