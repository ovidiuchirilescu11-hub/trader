"""Write 'Context pentru Claude.md' for the Claude Project on the owner's phone (another Claude account).

Usage: python tools/write_context.py [site_url]
The file stays local (gitignored); the owner uploads it once to a Claude Project.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

TEMPLATE = """# Context pentru Claude: aplicația mea TRADER

## Cine sunt
- Sunt începător în trading și vreau să învăț pe parcurs.
- Tranzacționez pe **XTB**: întâi doar acțiuni și ETF-uri reale, fără levier și fără CFD-uri.
- Stilul meu e **swing trading**: țin o poziție câteva zile sau săptămâni. Mă uit la lumânările zilnice și folosesc săptămânalul pentru trend.
- Regula mea de risc: pierd cel mult **1% din cont** dacă o tranzacție iese prost (stop-loss pus din prima secundă).
- Tranzacționez doar cu bani rămași după cheltuielile lunare, datorii și economii.
- Prima lună urmăresc recomandările pe bani virtuali, în pagina „Scor” a aplicației.

## Ce este TRADER
TRADER este aplicația mea de analiză: {url}
- **În fiecare seară** analizează cam 2.000 de instrumente: acțiuni din SUA, Europa și România, ETF-uri, aur, petrol, forex și crypto.
- **Metodele:** indicatori, peste 60 de formațiuni de lumânări, figuri grafice, suport și rezistență, Fibonacci, structura pieței, divergențe și volum.
- **Verificarea pe trecut:** pentru fiecare semnal, aplicația arată cât de des a funcționat pe acel instrument, de exemplu „în 61% din 38 de cazuri (de obicei: 54%)”.
- **Eticheta statistică:** „credibil” = statistic solid, „slab” = indiciu, „zgomot” = nu te baza pe el.
- **Verdictul:** CUMPĂRĂ / AȘTEAPTĂ / VINDE, cu scor 0–100 și încredere ridicată / medie / scăzută. „VINDE” înseamnă pentru mine: dacă o am, ies sau strâng stop-ul; nu fac short.
- **Planul:** intrare, stop-loss, țintă 1 și 2, raport câștig/risc, plus câte acțiuni să cumpăr pentru riscul de 1%.
- **Radarul (la 15 minute):** mă anunță când se atinge un preț de intrare, un stop sau o țintă, când apare un trend nou pe termen scurt, o mișcare mare sau o știre importantă. Semnalele de 15 minute sunt marcate „rapid, risc mai mare”.
- **Știrile și calendarul economic** au explicații: ce înseamnă, cum pot influența piața și ce învăț din ele.
- **„Scorul meu”** arată cum au ieșit toate recomandările aplicației pe bani virtuali. Asta îmi spune cât mă pot baza pe ea.

## Cum vreau să-mi răspunzi
Când lipesc un bloc copiat cu butonul „Copiază pentru Claude”:
1. **Fii consultantul meu.** Spune-mi clar ce ai face în locul meu: cumpăr, aștept sau ies. Spune și de ce, în cuvinte simple.
2. **Verifică dovezile:** cât de credibile sunt motivele (statisticile, eticheta) și dacă există riscuri (rezultate financiare apropiate, știri, evenimente economice, volatilitate).
3. **Verifică planul:** e stop-ul logic, sub suport? Merită raportul câștig/risc (minim 1:1,5, ideal 1:2)? Mărimea respectă riscul de 1%?
4. **Spune-mi ce urmăresc** în zilele următoare: la ce preț ies, ce m-ar face să mă răzgândesc.
5. **Învață-mă** un lucru din situația asta, cu o explicație scurtă.
6. **Fii sincer.** Nu-mi promite câștiguri. Dacă semnalele sunt slabe sau contradictorii, spune „nu merită acum”. Ține-mă disciplinat la riscul de 1% și la stop-loss.
7. **Răspunde în română**, scurt și concret.
"""


def main() -> None:
    url = sys.argv[1] if len(sys.argv) > 1 else "(adresa va fi adăugată după publicare)"
    out = ROOT / "Context pentru Claude.md"
    out.write_text(TEMPLATE.format(url=url), "utf-8")
    print(f"Am scris {out}")


if __name__ == "__main__":
    main()
