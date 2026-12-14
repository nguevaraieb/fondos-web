"""Valida universe_raw.py: largo, digito verificador del ISIN, duplicados y conteo por pestana."""
from universe_raw import RAW


def isin_ok(i):
    if len(i) != 12 or not i[:2].isalpha() or not i[-1].isdigit():
        return False
    digits = "".join(str(int(c, 36)) for c in i)
    total = 0
    for k, ch in enumerate(reversed(digits)):
        d = int(ch)
        if k % 2 == 1:
            d *= 2
            d = d - 9 if d > 9 else d
        total += d
    return total % 10 == 0


seen, total = {}, 0
for tab, s in RAW.items():
    L = s.split()
    bad = [i for i in L if not isin_ok(i)]
    dup = [i for i in L if i in seen]
    for i in L:
        seen.setdefault(i, tab)
    total += len(L)
    print(f"{tab:34s} {len(L):4d}  invalidos: {bad}  repetidos de otra pestana: {dup}")
print("total", total, "unicos", len(seen))
