# MVM integráció Home Assistanthoz

Nem hivatalos integráció az MVM Next ügyfélfiókhoz. Az MVM Next Android alkalmazás API-ját használja, ezért egy MVM-oldali változás elronthatja. Az MVM-mel nem áll kapcsolatban; az ikon az MVM Next alkalmazásé, a név és a logó az MVM védjegye.

## Mit ad

- **Fiók:** fizetendő összeg, nyitott számlák száma, következő fizetési határidő, lejárt tartozás jelzése, naptár.
- **Felhasználási helyenként:** fizetendő összeg, utolsó számla, folyószámla-egyenleg, diktálási és éves leolvasási időszak, „diktálás lehetséges” jelzés.
- **Mérőóránként és számlálónként:** az utolsó ismert mérőállás, érthető névvel (pl. „A1 fogyasztás”, „H fogyasztás csúcsidőben”). A tarifa nevét a villanyszámla részleteiből olvassa ki; ha ez nem sikerül, több mérőnél a gyári szám vége különbözteti meg őket.
- **Diktálás:** az `mvm.report_reading` művelet. Ha egy felhasználási helyen az MVM külön listáz több mérőt (pl. H tarifa), ezek állását külön hívásban kell megadni.

## Telepítés (HACS)

[![MVM hozzáadása a HACS-hoz](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=FabianGabor&repository=ha-mvm&category=integration)

1. Nyisd meg a fenti gombbal, vagy HACS → ⋮ → Egyéni tárolók → `https://github.com/FabianGabor/ha-mvm`, típus: integráció.
2. Töltsd le, majd indítsd újra a Home Assistantot.
3. Beállítások → Eszközök és szolgáltatások → Integráció hozzáadása → MVM.

Béta kiadásokhoz kapcsold be a HACS-eszközön a „Pre-release” kapcsolót.

## Biztonság és adatvédelem

- Az MVM bejelentkezését reCAPTCHA védi, ezért a saját böngésződben lépsz be, és az integráció beállításakor egy kimásolt címet illesztesz be (az űrlap leírja a lépéseket). A jelszavad nem jut el a Home Assistanthoz. Csak a bejelentkezéskor kapott megújító tokent menti el a Home Assistant beállításai közé. A token a Home Assistant mentéseiben is benne van, ezért a mentéseket védd.
- A diagnosztika nem tartalmaz nevet, címet, azonosítót, összeget vagy mérőállást.
- Az adatok 6 óránként frissülnek.

## Beállítási adatok

A beállításhoz egyetlen mező van: a bejelentkezés utáni, `omniapp://login?...` kezdetű cím. Asztali Chrome, Edge vagy Firefox böngészőben: új lap, F12 → Network fül, szűrő: `auth`, majd ugyanezen a lapon nyisd meg a bejelentkezési linket (a címét bemásolva, nem kattintva). Bejelentkezés után az `authenticate?` kezdetű, 302-es kérés `Location` válaszfejlécében találod. Az integrációnak nincsenek további beállításai. Ha más jelszóval vagy újra be akarsz lépni, az integrációnál válaszd az „Újrakonfigurálás” menüpontot.

## Beállítások

Az MVM megadja a számlákon szereplő tarifákat, de azt nem, melyik mérőhöz tartoznak. Az integráció akkor párosítja őket, ha egy felhasználási hely minden villanymérőjének utolsó leolvasása egyértelműen egy-egy külön tarifa legutóbbi számlájának utolsó napjára esik; addig a mérőállás nevében a gyári szám vége áll. Az integráció **Beállítás** gombjával mérőnként kézzel is megadhatod a tarifát (`Mérő`, majd `Tarifa`): az `Automatikus` a párosításra hagyja, a `Ne jelenjen meg` elrejti.

## Adatfrissítés

Az integráció 6 óránként tölti le az adatokat, és a diktálás után azonnal frissít. Az MVM adatai havonta néhányszor változnak.

## Támogatott szolgáltatások és eszközök

Az MVM Next fiók lakossági felhasználási helyei, a villany- és a gázmérők. A fiók és minden felhasználási hely külön eszköz. Az éves leolvasási időszak érzékelői alapból ki vannak kapcsolva.

## Mire jó

- Értesítés a fizetési határidő előtt vagy lejárt tartozásnál.
- Emlékeztető, amikor megnyílik a diktálási időszak, és diktálás Home Assistantból, akár saját mérőből olvasott értékkel.
- A számlák és a mérőállások követése az előzményekben.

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

## Ismert korlátok

- Az API nem hivatalos, az MVM bármikor megváltoztathatja.
- Bejelentkezni asztali böngészővel (Chrome, Edge vagy Firefox) lehet kényelmesen, a reCAPTCHA miatt.
- Egy diktálás egy felhasználási hely számlálóira szólhat.
- Az integráció nem fizet számlát és nem módosít más adatot az MVM-nél.

## Hibaelhárítás

- **„A kód lejárt”:** a kimásolt címet egy percen belül kell beilleszteni. Nyisd meg újra a linket.
- **Nem elérhető érzékelők:** az MVM nem válaszol, vagy a felhasználási hely eltűnt a fiókból. A napló megmondja, melyik rész nem olvasható. Az eltűnt hely eszköze törölhető.
- **„Nem tudni, hogy az MVM rögzítette-e”:** nézd meg az MVM oldalán, mielőtt újra diktálsz.
- Hibajegyhez csatold a diagnosztikát (az integrációnál: Diagnosztika letöltése).

## Eltávolítás

1. Beállítások → Eszközök és szolgáltatások → MVM → ⋮ → Törlés.
2. HACS → MVM → ⋮ → Eltávolítás, majd indítsd újra a Home Assistantot.

## Mérőállás diktálása

Először küldd be `confirm` nélkül: ekkor az MVM csak ellenőrzi az értéket, semmit nem rögzít.

```yaml
action: mvm.report_reading
data:
  readings:
    sensor.otthon_nappali_meroallas: 12100
  confirm: false
response_variable: ellenorzes
```

Ha minden rendben, küldd újra `confirm: true` értékkel. Ha az MVM az értéket szokatlannak tartja (kisebb az előzőnél vagy kiugróan nagy), a beküldéshez az `allow_unusual: true` is kell. Ha egy helyen több számláló van, egyszerre add meg mindet. Egyszerre egy diktálás futhat, és sikertelen adatfrissítés után csak a következő sikeres frissítéstől lehet diktálni. Ami egyszer elment, és lehet, hogy rögzült, ugyanazzal az értékkel 10 percig nem küldhető újra (ezt a Home Assistant újraindítása vagy az integráció újratöltése elfelejti).

## Fejlesztés

Lásd [AGENTS.md](AGENTS.md). Telepítés: `uv sync --locked`.
