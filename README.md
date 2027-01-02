<img alt="MVM integráció Home Assistanthoz. A rezsid, egy pillantásra: számlák, határidők, mérőállások az otthoni irányítópultodon. Nem hivatalos, közösségi integráció." src="https://raw.githubusercontent.com/FabianGabor/ha-mvm/beta/docs/images/fejlec.webp">

# MVM integráció Home Assistanthoz

**A villany- és gázszámláid, a határidők és a mérőállások egy helyen, az otthoni irányítópultodon.** Nem kell belépned az ügyfélfiókba, hogy megtudd, mennyit és meddig kell fizetned: egy egyszerű automatizálással a Home Assistant szólhat is, mielőtt lejárna.

[![MVM hozzáadása a HACS-hoz](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=FabianGabor&repository=ha-mvm&category=integration)

> Nem hivatalos integráció az MVM Next ügyfélfiókhoz. Az MVM Next Android alkalmazás API-ját használja, ezért egy MVM-oldali változás elronthatja. Az MVM-mel nem áll kapcsolatban; az ikon az MVM Next alkalmazásé, a név és a logó az MVM védjegye.

<img alt="Irányítópult három kártyával: az MVM fiók fizetendő összege és határideje, a villany A1 és H mérőállásai, valamint a gáz mérőállása és számlája" src="https://raw.githubusercontent.com/FabianGabor/ha-mvm/beta/docs/images/iranyitopult.png">

*A képernyőképeken minden adat kitalált.*

## Mit tud

- 💰 **Mennyit kell fizetni:** a fizetendő összeg és a nyitott számlák száma az egész fiókra, az összeg felhasználási helyenként is.
- ⏰ **Meddig kell fizetni:** a következő fizetési határidő, és külön jelzés, ha van lejárt tartozás.
- 🧾 **Számlák:** az utolsó számla összege, sorszáma, határideje és elszámolási időszaka, valamint a folyószámla-egyenleg.
- ⚡ **Mérőállások:** minden villany- és gázmérő utolsó ismert állása, érthető névvel (pl. „A1 fogyasztás”, „H fogyasztás télen”).
- 📅 **Naptár:** a diktálási időszakok és a fizetési határidők egy Home Assistant naptárban.
- 🔔 **Diktálási emlékeztető:** „diktálás lehetséges” jelzés, az időszak kezdete és vége, az éves leolvasás időszaka (ez utóbbi alapból kikapcsolva).
- 📈 **Előzmények:** a mérőállások változása hosszú távon is követhető a Home Assistant statisztikáiban.
- ✍️ **Diktálás Home Assistantból** (*csak a béta kiadásban*): [a mérőállás beküldése](#mérőállás-diktálása-béta) egy művelettel, akár saját mérőből olvasott értékkel.
- 🔒 **A jelszavad nálad marad:** a saját böngésződben lépsz be, az integráció a jelszót nem látja.

<img alt="Az Otthon felhasználási hely eszközoldala a mérőállásokkal, a diktálási időszakkal és a számlákkal" src="https://raw.githubusercontent.com/FabianGabor/ha-mvm/beta/docs/images/eszkoz.png">

<img alt="A Home Assistant naptárában a diktálási időszakok és a számlák fizetési határidői" src="https://raw.githubusercontent.com/FabianGabor/ha-mvm/beta/docs/images/naptar.png">

## Mire lesz szükséged

- Home Assistant 2026.10 vagy újabb, [HACS](https://hacs.xyz/) telepítve.
- MVM Next ügyfélfiók lakossági felhasználási hellyel.
- A bejelentkezéshez egy asztali Chrome, Edge vagy Firefox böngésző (telefonon nem megy kényelmesen).

## Telepítés

1. Nyisd meg a fenti **HACS** gombot. Ha nem működik: HACS → ⋮ → **Egyéni tárolók** → `https://github.com/FabianGabor/ha-mvm`, típus: **Integráció**.
2. A HACS-ban töltsd le az **MVM** integrációt.
3. Indítsd újra a Home Assistantot.
4. **Beállítások → Eszközök és szolgáltatások → Integráció hozzáadása → MVM.**
5. Jelentkezz be az alábbi lépésekkel.

## Bejelentkezés

Az MVM a bejelentkezést reCAPTCHA-val védi, ezért a saját böngésződben lépsz be, majd egyetlen sort másolsz át a Home Assistantba. Ugyanezeket a lépéseket a beállító ablak is kiírja.

1. A böngészőben nyiss egy **új lapot**.
2. Nyomd meg az **F12** billentyűt, és válaszd a **Network** (Hálózat) fület.
3. A szűrőmezőbe írd be: `auth`
4. A Home Assistant ablakában kattints **jobb gombbal** az **MVM bejelentkezés** linkre, és másold ki a címét. Bal gombbal ne kattints rá, mert másik lapot nyitna.
5. Illeszd be a címet az 1. lépésben nyitott lapon, és jelentkezz be.
6. Az oldal látszólag nem lép tovább, ez rendben van. Kattints a listában az `authenticate?` kezdetű, **302**-es kérésre. Ha már be voltál lépve, akkor az `auth?` kezdetűre.
7. A **Headers** (Fejlécek) fülön, a **Response Headers** (Válaszfejlécek) között másold ki a **Location** értékét. Így kezdődik: `omniapp://login?`
8. **Egy percen belül** illeszd be a Home Assistant ablakába, és kattints a **Mehet** gombra. Ha lejárt a kód, kezdd újra az 5. lépéstől.

*Az ábrán ① a 3. lépés, ② a 6. lépés, ③ a 7. lépés.*

<img alt="Illusztráció: a böngésző Network fülén az auth szűrő, az authenticate kérés és a válasz Location fejléce kitalált értékekkel" src="https://raw.githubusercontent.com/FabianGabor/ha-mvm/beta/docs/images/location-fejlec.png">

Firefoxban a listában `NS_ERROR_UNKNOWN_PROTOCOL` hiba állhat a kérés mellett. Ez is rendben van: a 302-es állapot és a Location fejléc a részleteknél látszik.

<details>
<summary>Így néz ki a beállító ablak a Home Assistantban</summary>

<img alt="A Bejelentkezés az MVM Next fiókba ablak a lépésekkel és a Location fejléc beviteli mezőjével" src="https://raw.githubusercontent.com/FabianGabor/ha-mvm/beta/docs/images/bejelentkezes.png" width="620">

</details>

Ha más jelszóval vagy újra be akarsz lépni, az integrációnál válaszd az **Újrakonfigurálás** menüpontot.

## Tarifák beállítása

Nem kötelező. Az MVM megadja a számlákon szereplő tarifákat, de azt nem, melyik mérőhöz tartoznak. Az integráció a villanyszámla PDF-jéből olvassa ki (ehhez letölti a legfrissebb számlákat, de nem tárolja őket); ha ez nem sikerül, több mérőnél a gyári szám vége különbözteti meg őket. Kézzel a villanymérők tarifája adható meg, miután legalább egy tarifát sikerült kiolvasni a számlákból:

1. **Beállítások → Eszközök és szolgáltatások → MVM → Beállítás** gomb.
2. Válaszd ki a mérőt.
3. Válaszd ki a tarifát. Az **Automatikus** a párosításra hagyja, a **Ne jelenjen meg** elrejti.

## Béta kiadások

**Beállítások → Eszközök és szolgáltatások → HACS → MVM** eszköz: kapcsold be a **Pre-release** kapcsolót (ha le van tiltva, előbb engedélyezd az entitást), telepítsd a legfrissebb bétát, majd indítsd újra a Home Assistantot. A béta újdonságai még nem feltétlenül kiforrottak.

## Mérőállás diktálása (béta)

A diktálás **csak a béta kiadásban** érhető el, a stabil verzióban nincs benne. Valódi fiókkal még nincs alaposan kipróbálva, és a rögzített mérőállás a számládra is hatással lehet, ezért beküldés után ellenőrizd az MVM-nél.

1. Először küldd be `confirm: false` értékkel: az MVM csak ellenőrzi az értéket, semmit nem rögzít.

   ```yaml
   action: mvm.report_reading
   data:
     readings:
       sensor.otthon_a1_fogyasztas: 12400
     confirm: false
   response_variable: ellenorzes
   ```

2. Nézd meg a választ: a `values` listában minden `quality` legyen `ok` (`below_last`: kisebb az előzőnél, `above_limit`: kiugróan nagy). Az `expected_invoice` a várható számla. Ha minden rendben, küldd újra `confirm: true` értékkel; a `recorded` mutatja, hogy rögzült-e.
3. Ha az MVM az értéket szokatlannak tartja (kisebb az előzőnél vagy kiugróan nagy), a beküldéshez `allow_unusual: true` is kell.

Tudnivalók:

- Az ellenőrzés is csak nyitott diktálási időszakban működik.
- Csak egész szám adható meg (saját mérő értékénél például `| int`).
- A mérőállás-érzékelőd neve eltérhet a példától, a Home Assistantban keresd ki.
- Ha egy mérőn több számláló van, egyszerre add meg mindet. Ha az MVM egy helyen külön listáz több mérőt (pl. H tarifa), ezeket külön hívásban küldd.
- Egyszerre egy diktálás futhat, és sikertelen adatfrissítés után csak a következő sikeres frissítéstől lehet diktálni.
- Ami egyszer elment, és lehet, hogy rögzült, ugyanazzal az értékkel 10 percig nem küldhető újra (ezt a Home Assistant újraindítása vagy az integráció újratöltése elfelejti).

## Automatizálási példák

A `telefon` helyére a saját telefonod értesítési műveletét írd.

<details>
<summary>Értesítés lejárt tartozásról</summary>

```yaml
alias: Lejárt MVM-tartozás
triggers:
  - trigger: state
    entity_id: binary_sensor.mvm_fiok_lejart_tartozas
    to: "on"
actions:
  - action: notify.mobile_app_telefon
    data:
      message: Lejárt MVM-számlád van.
```

</details>

<details>
<summary>Értesítés három nappal a fizetési határidő előtt, reggel 9-kor</summary>

```yaml
alias: Közeleg az MVM-számla határideje
triggers:
  - trigger: calendar
    entity_id: calendar.mvm_fiok_naptar
    event: start
    offset: "-63:00:00"
conditions:
  - condition: template
    value_template: "{{ 'fizetési határideje' in trigger.calendar_event.summary }}"
actions:
  - action: notify.mobile_app_telefon
    data:
      message: "Három nap múlva: {{ trigger.calendar_event.summary }}"
```

</details>

<details>
<summary>Emlékeztető, amikor megnyílik a diktálás</summary>

Az érzékelő neve a felhasználási helyed nevétől függ.

```yaml
alias: Lehet diktálni
triggers:
  - trigger: state
    entity_id: binary_sensor.otthon_diktalas_lehetseges
    to: "on"
actions:
  - action: notify.mobile_app_telefon
    data:
      message: Megnyílt a diktálási időszak.
```

</details>

## Biztonság és adatvédelem

- A jelszavad nem jut el a Home Assistanthoz. Csak a bejelentkezéskor kapott megújító tokent menti el a Home Assistant beállításai közé. A token a Home Assistant mentéseiben is benne van, ezért a mentéseket védd.
- A diagnosztika nem tartalmaz nevet, címet, azonosítót, összeget vagy mérőállást.
- Az integráció nem fizet számlát. A stabil verzió nem módosít adatot az MVM-nél; a béta is csak akkor, ha te diktálsz mérőállást.

## Jó tudni

- Az adatok 6 óránként frissülnek (diktálás után azonnal). Az MVM adatai havonta néhányszor változnak.
- A fiók és minden felhasználási hely külön eszköz. Az integráció villany- és gázmérőket kezel.
- Nyitott számla az, amin még van fizetnivaló. Ha az MVM szerint a fiókon nincs fizetendő összeg, vagy a számlán 0 Ft vagy jóváírás áll, az nem számít nyitottnak. Kivétel: ha van kiegyenlítetlen jóváírás, a többi számla akkor is nyitott marad, ha a fiók végösszege 0 Ft vagy negatív. A **folyamatban** lévő (feldolgozás alatti) számla sem nyitott, mert nincs vele teendőd.
- A **Következő fizetési határidő** „Ismeretlen”, ha nincs nyitott számla (a határidő a nyitott számlák közül a legkorábbi, ahogy az MVM küldi), vagy ha az MVM adataiból nem derül ki a határidő vagy az, hogy a számla ki van-e fizetve. A **diktálási időszak** dátumai akkor „Ismeretlenek”, ha az MVM nem ad meg időszakot a felhasználási helyhez.
- Az API nem hivatalos, az MVM bármikor megváltoztathatja.

## Hibaelhárítás

- **„A kód lejárt”:** a kimásolt címet egy percen belül kell beilleszteni. Nyisd meg újra a linket.
- **Nem elérhető érzékelők:** az MVM nem válaszol, vagy a felhasználási hely eltűnt a fiókból. A napló megmondja, melyik rész nem olvasható. Az eltűnt hely eszköze törölhető.
- **„Nem tudni, hogy az MVM rögzítette-e”** (béta): nézd meg az MVM oldalán, mielőtt újra diktálsz.
- Hibajegyhez csatold a diagnosztikát (az integrációnál: Diagnosztikai adatok letöltése).

## Eltávolítás

1. Beállítások → Eszközök és szolgáltatások → MVM → ⋮ → Törlés.
2. HACS → MVM → ⋮ → Eltávolítás, majd indítsd újra a Home Assistantot.

## Fejlesztés

Lásd [AGENTS.md](AGENTS.md). Telepítés: `uv sync --locked`.
