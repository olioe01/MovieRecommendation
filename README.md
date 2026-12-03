# Filmajánló – helyben futó, MI-alapú személyre szabott film-, sorozat- és könyvajánló

A program az értékeléseidből megtanulja az ízlésedet, és egyre pontosabb ajánlásokat ad. Három, egymástól
**teljesen független** része van – **Filmek**, **Sorozatok** és **Könyvek** –, mindegyik a bal oldali menüben
lenyitható, saját értékeléssel és ajánlással, és mindegyik **csak a saját értékeléseiből tanul** (filmet a
filmes, sorozatot a sorozatos, könyvet a könyves adataidból ajánl).
Az ajánlás teljes egészében **a saját gépeden** készül: nincs ChatGPT, külső LLM vagy fizetős
MI-szolgáltatás. Külső hálózatot csak a filmadatok letöltése (TMDB API) és az embeddingmodell
első letöltése (Hugging Face) használ. GPU nem kell.

## Fő funkciók

| Terület | Mit tud |
|---|---|
| Filmadatbázis | TMDB-ből kötegelt, **folytatható** import (több ezer film), duplikációmentes upsert, csak a hiányzó adatlapok letöltése, régi adatok frissítése, rate limit kezelése (429 + `Retry-After`), párhuzamos letöltés |
| Sorozatok | Sorozatok is (TMDB, külön importforrások), az ajánlásnál választható: **film, sorozat vagy mindkettő**, és hogy **mely adataidból** tanuljon (filmes, sorozatos vagy mindkettő). Csak a teljes sorozat értékelhető; a **részek pipálhatók** évadonként/részenként vagy „idáig jutottam” módon, értékelés szerint színezett évad×rész hőtérképpel, és a megnézett részek aránya az ajánlót is tanítja |
| Profilok | Több független profil: értékelések, kedvencek, megnézendők, megnézett filmek, elutasított ajánlások, kedvelt/nem kedvelt műfajok, vélemények, korábbi ajánlások |
| Értékelés | 1–10-es összpontszám + 12 opcionális szempont (történet, plot twist, romantika, humor, elvontság, pszichológiai mélység, izgalom, érzelmi hatás, karakterfejlődés, atmoszféra, befejezés, eredetiség) + rövid vélemény |
| Ajánló | Sentence Transformers (`all-MiniLM-L6-v2`) embeddingek, súlyozott pozitív és negatív ízlésprofil, koszinusz-hasonlóság, kNN-alapú várható értékelés, műfaj-/rendező-/színész-/kulcsszó-affinitás, közösségi minőség, visszajelzések, MMR-diverzifikáció |
| Színészek, rendezők | Filmkereső színész/rendező szerint, ajánlás egy adott színész/rendező filmjeiből a saját ízlésed szerint rangsorolva, „Kedvenc színészedtől / rendeződtől” sorok a főoldalon, a film adatlapjáról egy kattintással a szereplők filmjei |
| Hangulat | 12 hangulat csúszkákkal + magyar szabadszöveges kérés helyi értelmezése, keverve a tanult ízléssel |
| Közös filmnézés | 2+ profil, résztvevőnkénti súly, „misery penalty” és vétó a valakinek várhatóan nem tetsző filmekre |
| Tanítható modell | Random Forest Regressor, amely csak akkor aktiválódik, ha keresztvalidációban mérhetően jobb az alapmodellnél |
| Profiltörlés | A Profilok oldalon (és a Beállításokban) **csak jelszóval**; a jelszónak csak a sózott PBKDF2-hash-e van a kódban (`core/profile_guard.py`, felülírható a `PROFILE_DELETE_PASSWORD_HASH` változóval). A törölt profilt a szinkron más gépek régi helyi adataiból sem hozza vissza |
| Profilok | Az összes profil áttekintése, kinek mi tetszett, kereshető és szűrhető lista (profil, műfaj, pontszám, kedvenc, vélemény), filmenkénti összehasonlítás |
| Könyvek | Open Library-adatok (ingyenes, **API-kulcs nélkül**), egy kattintásos kezdőcsomag (kb. 1500 ismert könyv műfajonként, magyar irodalommal), magyar kiadási cím, ahol ismert. **Ismerkedés** oldal azoknak is, akik keveset olvastak: „Érdekel / Nem érdekel / Olvasandó” jelölés vagy pontszám – mind tanítja az ajánlót. Olvasási haladás oldalszámmal, félbehagyott könyvek, szerző szerinti ajánlás, hangulat és szabadszöveges kérés („rövid, elgondolkodtató sci-fi”), saját statisztika és saját Random Forest-modell |
| Statisztikák | Megfigyelt vs. becsült preferenciák, eloszlás, kedvenc műfajok/rendezők/színészek/témák, ajánlások eredményessége, ízlésprofil változása |
| Adatmozgatás | Profil export/import (JSON), értékelések (CSV), teljes filmkatalógus (JSON/CSV) |

## Telepítés – egy sorral

### Windows

Nyisd meg a **PowerShellt** (Start menü → „PowerShell”), másold be ezt a sort, és nyomj Entert:

```powershell
irm https://raw.githubusercontent.com/olioe01/MovieRecommendation/main/install.ps1 | iex
```

Ennyi. Rendszergazdai jog, Git vagy előre telepített Python nem kell. A telepítő:

1. Telepíti a Python 3.12-t, ha nincs megfelelő a gépen (csak a te felhasználódra).
2. Letölti a programot ide: `%LOCALAPPDATA%\Filmajanlo`.
3. Telepíti a szükséges csomagokat és a helyi MI-modellt. Első alkalommal ez 3–6 perc és kb. 700 MB.
4. Létrehozza az asztali és a Start menüs **Filmajánló** ikont, és elindítja a programot a böngészőben.

Később az asztali ikonnal indíthatod. **Frissítés:** futtasd újra ugyanezt a sort. A beállításaid és
az adataid megmaradnak.

### Linux / macOS

```bash
curl -fsSL https://raw.githubusercontent.com/olioe01/MovieRecommendation/main/install.sh | bash
```

Ehhez Python 3.10–3.13 kell (Ubuntun: `sudo apt install python3 python3-venv`, macOS-en:
`brew install python@3.12`). A program helye: `~/Filmajanlo`. Indítás: `~/Filmajanlo/filmajanlo.sh`.

### Első indítás

A program megkérdezi, honnan jöjjenek a filmek. Fájlt nem kell szerkeszteni:

* **Közös adatbázis címe.** Ha valaki (pl. a barátod) megosztotta veled. A profilok és az
  értékelések szinkronizálódnak: amit te értékelsz, az nála is megjelenik, és fordítva.
* **Saját TMDB-kulcs** (ingyenes: <https://www.themoviedb.org/settings/api>). Utána egy gombnyomással
  letölthetsz kb. 500 ismert filmet.

Ezek később a *Beállítások → Filmadatbázis → Kapcsolatok* résznél módosíthatók.

### Kézi telepítés fejlesztőknek

```bash
git clone https://github.com/olioe01/MovieRecommendation.git && cd MovieRecommendation
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt
cp .env.example .env                                      # opcionális: a kulcsok a felületen is megadhatók
streamlit run app.py
```

## Első lépések

1. **Profil:** a bal oldali sávban hozz létre egy profilt (közös adatbázisnál válaszd ki a sajátodat).
2. **Filmek importálása:** *Beállítások → Filmadatbázis*. Ajánlott forrás: „Legtöbb szavazatot
   kapott (ismert) filmek”. 25 oldal kb. 500 film; 100–250 oldal kb. 2000–5000 film. Az import
   bármikor megszakítható, és onnan folytatódik, ahol abbamaradt. Az embeddingek az import után
   automatikusan elkészülnek (első alkalommal a ~90 MB-os modell letöltődik).
3. **Gyors betanítás:** *Filmek értékelése → Gyors betanítás*. Értékelj 10–30 ismert, különböző
   műfajú filmet; amit nem láttál, hagyd „Nem láttam” állásban.
4. **Ajánlások:** *Főoldal* és *Neked ajánlott*. Minden kártyán vannak gyorsműveletek: Megnéztem,
   Értékelem, Érdekel, Nem érdekel, Megnézendő, Hasonló filmek, Kedvenc, Részletek.
5. **Fejlettebb modell:** legalább 30 értékelés után *Beállítások → MI-modell → Kiértékelés és tanítás*.

### Parancssor (nagy importokhoz)

```bash
python cli.py import --source most_voted --pages 150   # Ctrl+C: szabályos leállás, később folytatható
python cli.py import --source top_rated --pages 100
python cli.py import --source tv_most_voted --pages 50 # sorozatok (tv_popular, tv_top_rated is van)
python cli.py details                                  # hiányzó adatlapok
python cli.py embeddings                               # hiányzó embeddingek
python cli.py refresh --days 30 --limit 2000           # régi adatlapok frissítése
python cli.py evaluate --user Anna                     # reprodukálható kiértékelés (JSON)
python cli.py train --user Anna
python cli.py status
python cli.py copy-db --target "sqlite:///mentes.db"   # a helyi adatbázis teljes másolata (biztonsági mentés)
```

## Közös adatbázis több géphez (automatikus szinkron)

**Beépítve, jelszóval védve:** a `shared_config.enc` fájl titkosítva tartalmazza a közös adatbázis
címét és a TMDB-kulcsot. Első indításkor a program egyszer kéri a jelszót, utána a gép megjegyzi,
és automatikusan szinkronizál. Új cím vagy jelszó: `python cli.py seal-config`.

### Mi van helyben és mi a felhőben? (v1.6.0-tól)

A program **mindig a helyi** `data/movies.db` adatbázissal dolgozik, ezért gyors, és internet nélkül
is működik. A felhőbe **csak a lehető legkevesebb adat** kerül (`database/cloud_sync.py`):

| Helyben (minden gépen külön) | A felhőben (közös) |
|---|---|
| filmkatalógus, adatlapok, embeddingek | **profilok** (név) |
| listák (kedvenc, megnézendő, elutasított …), műfaj-preferenciák | **értékelések**: melyik film/sorozat, pontszám, vélemény |
| sorozatok „hol tartasz” haladása | (+ filmenként egy pár mezős csonk: cím, év, poszter) |
| ajánlási napló, betanított modellek | |

A felhőben egyetlen kis tábla van (`sync_records`); két profil néhány száz értékelése együtt
~100–300 KB. Üresjáratban egy szinkronkör pár bájtot mozgat, így az ingyenes Neon-keret
(5 GB/hó adatforgalom) bőven elég. **A korábbi verziók minden indításkor a teljes katalógust
letöltötték a felhőből – ez merítette ki a keretet.**

* **Mikor szinkronizál?** Induláskor, minden értékelés/profilváltozás után (a háttérben, pár
  másodpercen belül), és oldalváltáskor legfeljebb percenként megnézi, van-e változás a másik gépen
  (ha nincs, ez egyetlen pár bájtos lekérdezés, zár és írás nélkül).
* **Törlés is átmegy** (értékelés törlése, profil törlése). Ütközésnél (ugyanazt a filmet mindkét
  gépen átértékelték) a frissebb nyer.
* **Másik gépen értékelt, itt még nem letöltött film:** csonkként megjelenik, és ha van TMDB-kulcs,
  a háttérben letöltődik az adatlapja és a vektora.
* **Internet nélkül** minden helyben mentődik, és a kapcsolat visszatérése után magától átkerül.
* **Átállás a régi (≤ 1.5.x) közös adatbázisról:** az első induláskor a profilok és az értékelések
  átkerülnek az új szinkrontáblába, és **gépenként egyszer** letöltődik a filmkatalógus (hogy ne
  kelljen újra importálni). v1.6.1-től ugyanígy egyszer átjönnek a helyi adatok is (listák,
  „nem láttam” jelölések, sorozatok haladása, műfaj-preferenciák, ajánlási napló) – csak a
  hiányzók, semmi nem íródik felül, törölt profilé nem jön vissza. A régi táblák a felhőben maradnak, de a program már nem használja őket;
  a régi verziójú példányok ettől helyi módba váltanak, és frissítésre szólítanak fel.

### Beállítás (egyszer)

1. Hozz létre egy ingyenes PostgreSQL-adatbázist, pl. a **Neon** oldalán (<https://neon.tech>,
   bankkártya nélkül; régiónak válassz európait, pl. *Frankfurt*). A projekt létrehozása után a
   *Connection string* mezőből másold ki a címet. Ilyesmi lesz:
   `postgresql://felhasznalo:jelszo@ep-xxx.eu-central-1.aws.neon.tech/neondb?sslmode=require`
   (A Supabase vagy bármely más PostgreSQL 13+ is megfelel.)
2. **Mindkét gépen** a programban: *Beállítások → Filmadatbázis → Kapcsolatok → Közös adatbázis*,
   illeszd be a címet, és nyomd meg a *Csatlakozás* gombot.

A bal oldali sávban a „Profilok és értékelések szinkronizálva” felirat jelzi, hogy működik.
Új gépen a filmeket a TMDB-ről kell letölteni (*Beállítások → Filmadatbázis*); a profilok és az
értékelések maguktól megjelennek.

### Verziók és frissítés

* A program verziója a jobb alsó sarokban látszik (a `VERSION` fájlból).
* **Frissítés automatikus:** az indító ikon minden indításkor megnézi a GitHubot, és ha újabb verzió
  van, letölti (`update.ps1` / `update.sh`); a beállítások és az adatok megmaradnak.
* Ha a felhős szinkrontábla formátumát egy újabb verzió már megváltoztatta, a régebbi program
  figyelmeztet, és addig csak helyben ment.
* Fejlesztőknek: kiadáskor a `VERSION` fájlban növeld a verziószámot.

### Fontos tudnivalók

* A `DATABASE_URL` **jelszót tartalmaz**: aki ismeri, a profilokat és az értékeléseket olvashatja és
  módosíthatja. Csak olyanokkal oszd meg, akikkel közösen szeretnéd használni.
* A profilokhoz nincs jelszó: aki ugyanazt az adatbázist használja, bármelyik profilt kiválaszthatja.

## Weboldal (alapból kikapcsolva)

**A program helyben fut**, bejelentkezés nélkül: a profilt a bal oldali sávban választod ki, és a
közös adatbázis miatt minden gépen ugyanazok a profilok és értékelések látszanak. A felhős változat
alapból csak egy tájékoztatót mutat; a `WEB_ENABLED=1` titkos változóval kapcsolható vissza.

A program weboldalként is futhat (ingyenesen a Streamlit Community Cloudon, vagy Dockerrel bárhol), bejelentkezéssel:

* **Regisztráció:** felhasználónév + e-mail + jelszó; az e-mail-címet egy kóddal kell megerősíteni.
* **Belépés:** felhasználónév/e-mail + jelszó. „Maradjak bejelentkezve” esetén az eszköz 30 napig
  megjegyzi. Kétlépcsős belépés (jelszó + e-mailes kód) a `LOGIN_EMAIL_CODE=1` változóval kapcsolható be.
* **Elfelejtett jelszó:** új jelszó e-mailes kóddal (minden eszközről kijelentkeztet).
* Mindenki csak a saját profilját kezelheti; a közös filmnézésnél egymás ízlését látjátok.
* Ugyanazt a közös adatbázist használja, mint a telepített program.

Üzemeltetés: a tárhely titkos változói (Streamlit Cloud: *Settings → Secrets*) `DATABASE_URL`, `TMDB_READ_TOKEN`, `BREVO_API_KEY` (e-mail-küldés,
<https://brevo.com>), `MAIL_FROM`, opcionálisan `PROFILE_CLAIMS` (`profilnév:email` – meglévő profil
átvétele regisztrációkor). Feltöltés: `HF_TOKEN=... ./deploy_hf.sh felhasznalo/filmajanlo`.

## Hogyan működik az ajánlás?

### 1. Embeddingek

Minden filmhez egy szöveg készül: angol cím, műfajok, TMDB-kulcsszavak és az angol leírás. Az
`all-MiniLM-L6-v2` angol nyelvű modell, ezért angol szöveget kap; magyar leírás csak akkor kerül
bele, ha nincs angol. A 384 dimenziós, normalizált vektor `float32` formában az SQLite-ba kerül
(`movies.embedding`) a szöveg SHA-256 hash-ével együtt. Újraszámolás csak akkor történik, ha a
szöveg megváltozik (adatfrissítés), vagy másik modellre váltasz. A memóriában a katalógus egyetlen
`n × 384` mátrix, amelyet a rendszer automatikusan újratölt, ha új embedding érkezik. A rövid
lekérdezések (hangulatok, szöveges kérések) vektorai LRU-gyorsítótárba kerülnek.

### 2. Ízlésprofil (`ai/preference_model.py`)

Minden értékelés vagy listamódosítás után a profil automatikusan újraépül:

* **Pozitív profil:** a ≥ 7-re értékelt filmek embeddingjeinek súlyozott átlaga, súly: `pontszám − 6`.
  Kedvenc film: +1,5. „Érdekel” / „Megnézendő”: gyenge pozitív jel.
* **Negatív profil:** a ≤ 4-re értékelt filmekből, súly: `5 − pontszám`. A **„Nem érdekel”** csak
  0,35-ös súllyal kerül ide. Ez szándékosan jóval gyengébb egy rossz értékelésnél (egy 1-es pontszám
  súlya 4). A film nem kerül vissza az ajánlásokba.
* **Frissesség:** a régebbi értékelések súlya fokozatosan feleződik (legfeljebb a felére). A
  referenciaidő a legutolsó értékelés ideje, így a kiértékelés reprodukálható.
* **Affinitások:** műfajonként, rendezőnként, színészenként és kulcsszavanként az átlagodhoz képesti
  eltérés, **zsugorítással** (`Σ(pontszám − átlag) / (n + k)`), így egyetlen film nem okoz szélsőséges
  becslést.
* **Szempont-preferencia:** a részletes értékelésekből becsült fontosság (−1…+1). A rendszer
  elsősorban a jól értékelt filmeknél figyeli, mely szempontokra adtál magas pontot.

### 3. Rangsorolás (`ai/recommender.py`)

Minden még nem látott, nem elutasított filmre:

| Komponens | Forrás |
|---|---|
| szemantikai | `cos(film, pozitív profil) − 0,6 · cos(film, negatív profil)` (z-normalizálva) |
| várható értékelés | kNN: a 20 leghasonlóbb értékelt film `max(sim,0)²`-tel súlyozott, átlagra zsugorított pontszáma + műfaj-/rendezőkorrekció. Ha aktív a Random Forest, annak becslése |
| műfaj, rendező, színész, kulcsszó | zsugorított affinitások |
| szempont | a szempont-preferenciák és a film szempont-illeszkedése |
| közösségi | Bayes-i súlyozott TMDB-értékelés (IMDb-formula) + népszerűség |
| kifejezett műfajok | kedvelt (+) / nem kedvelt (−) műfajok |
| visszajelzés | a sokszor mutatott, de válasz nélkül hagyott filmek enyhe büntetése; az „Érdekel” enyhe bónusza |

A személyes és az általános (közösségi) rész aránya az adatmennyiségtől függ:
`bizalom = n / (n + 8)`. Kevés értékelésnél (**cold start**) a közösségi értékelés, a megadott
műfajok és a diverzifikáció dominál, később a személyes jelek. A végső listát **MMR** diverzifikálja,
hogy ne kerüljön egymás mellé sok szinte azonos film.

Az **ajánlási pontszám (0–100)** a z-normalizált összpontszám monoton leképezése. Ez relatív
rangsorolási érték, **nem valószínűség**. A felület ezt mindenhol jelzi. A „Becsült értékelésed”
modellbecslés.

**Indoklás:** csak ténylegesen kiszámolt adat kerül bele: a leghasonlóbb, általad magasra értékelt
filmek (koszinusz-hasonlósággal), az átlagod feletti műfajok tényleges átlaga és darabszáma,
rendezők és színészek az értékeléseid alapján, közös TMDB-kulcsszavak, közösségi értékelés,
illetve figyelmeztetés, ha a film egy rosszul értékelt filmedre hasonlít.

### 4. Hangulat és szabad szöveg

Minden hangulathoz (`ai/facets.py`) három jel tartozik:
1. egy angol horgonymondat embeddingje → **szemantikai becslés**,
2. TMDB-műfajok és kizáró műfajok → **ellenőrzött adat**,
3. TMDB-kulcsszó-minták (pl. *twist*, *surreal*) → **ellenőrzött adat**.

A felületen a kék keretes címkéket TMDB-adat támasztja alá. A szaggatott keretes, „(becslés)”
jelölésű címkék csak a leírás szemantikai hasonlóságán alapulnak, ezeket a rendszer nem mutatja
tényként.

A magyar szabadszöveges kérést (`ai/query_interpreter.py`) egy helyi, filmes szókincsre épülő
szótár angol kulcskifejezésekre bővíti. Felismeri a hangulatokat, a műfajokat, a témákat, a
tagadást („ne legyen horror”, „horror nélkül”), az évtizedet („90-es évekbeli”, „2010 utáni”) és a
hosszt („rövid”). A kifejezetten tiltott műfajok kizáró szűrők. A bővített szöveget ugyanaz a helyi
modell vektorizálja. A *Aktuális igény ↔ tanult ízlés* csúszka keveri a kettőt. Az oldal
megmutatja, hogyan értelmezte a kérést.

> **A történet összetettségéről** a TMDB nem ad megbízható adatot. Az „összetett történet”
> igényt a rendszer csak szemantikai hasonlósággal és kapcsolódó TMDB-kulcsszavakkal
> (pl. *nonlinear timeline*) közelíti, és nem állítja tényként.

### 5. Közös filmnézés (`ai/group_recommender.py`)

Minden résztvevőre külön kiszámolja a rangsort és a várható értékelést. A közös pontszám:

```
súlyozott átlagos elégedettség
 − szigorúság · 1,5 · Σ súly · max(0, 6,5 − várható értékelés)² / 4     (misery penalty)
 + szigorúság · 0,4 · legkisebb elégedettség
```

0,5-ös szigorúság felett vétó érvényes: kiesik az a film, amely bárkinél 4,5 alatti várható
értékelést kap. A résztvevők súlya csúszkával állítható („kinek az ízlése számítson jobban ma este”).

### 6. Tanítható modell és kiértékelés (`ai/rating_model.py`, `ai/evaluation.py`)

* Jellemzők: hasonlóság a pozitív és negatív profilhoz, kNN-becslés és -hasonlóság, affinitások,
  szempontbónusz, közösségi adatok, év, játékidő, az alapmodell becslése.
* **Adatszivárgás nélkül:** 5-szörös keresztvalidáció, rögzített véletlenmaggal (`RANDOM_SEED`).
  Minden körben az ízlésprofil és minden jellemző **csak a tanítórészből** készül. A tesztfilmekhez
  tartozó egyéb jelzéseket (kedvenc, érdekel, megnézendő …) is eltávolítja. A Random Forest
  tanítósorainak jellemzői *out-of-fold* módon készülnek, vagyis egyik film sem látja a saját
  célértékét.
* Összehasonlított modellek: naiv átlag, alapmodell, Random Forest, RF + alapmodell keveréke
  (RMSE, MAE, Spearman-ρ).
* A fejlettebb modell **csak akkor aktiválódik**, ha az RMSE legalább `ML_IMPROVEMENT_THRESHOLD`
  (alapból 2%) arányban jobb az alapmodellnél. Egyébként marad az alapmodell. A modellek a
  `data/models/` mappába kerülnek, a metrikák pedig a `trained_models` táblába.

## Sorozatok

* **Tárolás:** a sorozatok ugyanabban a `movies` táblában vannak, mint a filmek, `media_type = "tv"`
  jelöléssel és **negatív azonosítóval** (TMDB-sorozat #1399 → `-1399`), mert a TMDB film- és
  sorozatazonosítói ütközhetnek. Így az értékelés, a listák, az embedding, a szinkron és az ajánló
  változtatás nélkül működik rájuk is.
* **Műfajok:** a csak sorozatoknál létező összevont TMDB-műfajok a filmes megfelelőikre képződnek
  („Action & Adventure” → Akció + Kaland, „Sci-Fi & Fantasy” → Sci-Fi + Fantasy, „War & Politics” →
  Háborús), így a kedvelt műfajok és az affinitások közösek.
* **Részek:** az `episodes` tábla évadonként, a rész TMDB-értékelésével; csak akkor töltődik le, amikor
  először megnyitod a sorozat részeit (futó sorozatnál naponta frissül). A különkiadások (0. évad)
  kimaradnak.
* **Gyors rögzítés (Sorozataim oldal):** „+1 rész”, „Több rész…” (N rész egyszerre), „Évad végéig”,
  szöveges „Hol tartasz?” (`S3E5`, `3x5`, `3 5`), és a részek kattintható, értékelés szerint színezett
  rácsa: egy kattintás = „idáig láttam” (újra kattintva egyet visszalép), vagy „csak ezt (ki/be)” mód.
  A főoldalon „Folytasd a sorozataidat” sor.
* **Haladás:** az `episode_progress` tábla a megnézett részeket tárolja profilonként. Részt **nem
  lehet értékelni**, csak a teljes sorozatot. Ha minden megjelent részt láttál, a sorozat a
  „Megnézett” listára kerül.
* **Ajánló:** a megnézett részek aránya implicit pozitív jel (súly: 0,3 + 1,2 × arány), az elkezdett
  sorozatot nem ajánlja újra. A közösségi minőséget (Bayes-i súlyozott értékelés) a filmekre és a
  sorozatokra külön számolja, mert a sorozatok jóval kevesebb szavazatot kapnak. A „Hasonlók” filmhez
  filmet, sorozathoz sorozatot ad. Az adatforrás-választásnál („csak sorozatos adataimból”) a profil
  csak a sorozatos jelzésekből épül, de a már látott filmeket ekkor sem ajánlja.

## Architektúra

```text
MovieRecommender/
├── app.py                    # Streamlit belépési pont, navigáció, profilválasztó
├── cli.py                    # parancssori kötegelt műveletek
├── config.py                 # beállítások környezeti változókból, naplózás
├── core/
│   ├── constants.py          # listatípusok, értékelési szempontok, műfaj-ID-k
│   └── container.py          # függőségek összekötése (DI)
├── database/
│   ├── models.py             # SQLAlchemy ORM-modellek
│   ├── connection.py         # engine, tranzakciós session
│   ├── migrations.py         # verziózott sémamigrációk (schema_version tábla)
│   ├── transfer.py           # teljes adatbázis átmásolása (pl. SQLite → PostgreSQL)
│   └── repositories.py       # Repository réteg
├── services/                 # Service réteg
│   ├── tmdb_service.py       # TMDB-kliens: rate limit, retry, normalizálás
│   ├── import_service.py     # kötegelt, folytatható import
│   ├── movie_service.py      # keresés, cold start válogatás
│   ├── user_service.py       # profilok, listák, műfajok
│   ├── rating_service.py     # értékelések
│   ├── series_service.py     # sorozatrészek, nézési haladás
│   ├── recommendation_service.py  # MI-modulok összefogása, gyorsítótárak
│   ├── stats_service.py      # statisztikák
│   └── export_service.py     # CSV/JSON import-export
├── ai/                       # MI-modulok (UI- és adatbázis-függetlenek)
│   ├── embeddings.py         # Sentence Transformers, embedding-cache
│   ├── catalog.py            # vektorizált, memóriabeli katalógus
│   ├── facets.py             # hangulatok és szempontok jellemzői
│   ├── preference_model.py   # ízlésprofil + jellemzőszámítás
│   ├── query_interpreter.py  # magyar szabad szöveg értelmezése
│   ├── recommender.py        # rangsorolás, indoklás, hasonló filmek
│   ├── group_recommender.py  # közös ajánlás
│   ├── rating_model.py       # Random Forest modell
│   └── evaluation.py         # reprodukálható kiértékelés
├── components/               # újrahasznosítható UI-elemek (kártyák, dialógusok, diagramok, CSS)
├── views/                    # a menüpontok oldalai (szándékosan nem „pages”, lásd lent)
├── install.ps1 / install.sh  # egysoros telepítők
├── tests/                    # automatikus tesztek (hálózat és letöltött modell nélkül)
├── data/                     # SQLite-adatbázis, modellek, naplók (futáskor jön létre)
├── .streamlit/config.toml    # sötét téma
├── .env.example
└── requirements.txt
```

Az oldalak mappája szándékosan `views/` és nem `pages/`: a Streamlit a `pages/` nevű mappát
közvetlen linkkel megnyitva a régi, automatikus navigációval töltené be, és ilyenkor eltűnne az
oldalsáv.

Az `ai/` modulok nem függenek a Streamlittől. Az adatbázist csak a `Catalog.load` és az
`EmbeddingService` éri el (a repositorykon keresztül), így a modellek önállóan tesztelhetők és
cserélhetők.

**Adatbázis-migráció:** új sémaváltozásnál a `database/migrations.py` `MIGRATIONS` listáját kell
bővíteni (pl. `_add_column_if_missing`). Az alkalmazás indításkor lefuttatja a még hiányzó lépéseket.

**Naplózás:** konzolra és a `data/logs/app.log` forgó fájlba.

## Tesztek

```bash
python -m pytest
```

PostgreSQL-en is futtatható (minden teszt előtt kiüríti a megadott adatbázist!):
`TEST_DATABASE_URL=postgresql://... python -m pytest`

A tesztek hamis TMDB-klienssel és determinisztikus hash-encoderrel futnak, így nem kell hozzájuk
hálózat, API-kulcs vagy letöltött modell. Lefedik:

* a migrációkat;
* az importot: duplikációmentesség, felesleges API-hívások elkerülése, folytatás hiba és
  megszakítás után, embedding-érvénytelenítés szövegváltozáskor;
* a TMDB-klienst: 429 és újrapróbálkozás, hibakezelés, rate limiter;
* az ajánlót: az ízlés követése, a látott filmek kizárása, a „Nem érdekel” és a rossz értékelés
  eltérő súlya, cold start, hangulat és szöveg, tiltott műfaj, hasonló filmek;
* a közös ajánlást: misery penalty, résztvevői súlyok;
* a kiértékelést: reprodukálhatóság, szivárgásmentes részhalmaz, aktiválási feltétel;
* az exportot és az importot oda-vissza, az adatbázis-másolást, valamint a statisztikákat.

## Ismert korlátok

* Az `all-MiniLM-L6-v2` angol modell. A magyar kéréseket szótáras bővítés teszi érthetővé, ami a
  szótárban nem szereplő ritka kifejezéseknél gyengébb. `EMBEDDING_MODEL=paraphrase-multilingual-MiniLM-L12-v2`
  beállítással többnyelvű modellre lehet váltani. Ekkor a meglévő embeddingek újragenerálásra
  várnak (*Beállítások → Embeddingek*).
* A „spoilermentes leírás” a TMDB-összefoglaló első mondatai. A TMDB-összefoglalók általában
  spoilermentesek, de ezt a rendszer nem tudja garantálni.
* A hangulati címkék egy része szemantikai becslés. Ezeket a felület külön jelöli.
