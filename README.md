# MVM integráció Home Assistanthoz

Nem hivatalos integráció az MVM Next ügyfélfiókhoz. Az MVM Next Android alkalmazás API-ját használja, ezért egy MVM-oldali változás elronthatja. Az MVM-mel nem áll kapcsolatban.

## Mit ad

- **Fiók:** fizetendő összeg, nyitott számlák száma, következő fizetési határidő, lejárt tartozás jelzése, naptár.
- **Felhasználási helyenként:** fizetendő összeg, utolsó számla, folyószámla-egyenleg, diktálási és éves leolvasási időszak, „diktálás lehetséges” jelzés.
- **Mérőóránként és számlálónként:** az utolsó ismert mérőállás.
- **Diktálás:** az `mvm.report_reading` művelet.

## Telepítés (HACS)

1. HACS → ⋮ → Egyéni tárolók → `https://github.com/FabianGabor/ha-mvm`, típus: integráció.
2. Töltsd le, majd indítsd újra a Home Assistantot.
3. Beállítások → Eszközök és szolgáltatások → Integráció hozzáadása → MVM.

Béta kiadásokhoz kapcsold be a HACS-eszközön a „Pre-release” kapcsolót.

## Biztonság és adatvédelem

- Az MVM bejelentkezését reCAPTCHA védi, ezért a saját böngésződben lépsz be, és az integráció beállításakor egy kimásolt sort illesztesz be (az űrlap leírja a lépéseket). A jelszavad nem jut el a Home Assistanthoz. Csak a bejelentkezéskor kapott megújító tokent menti el a Home Assistant beállításai közé. A token a Home Assistant mentéseiben is benne van, ezért a mentéseket védd.
- A diagnosztika nem tartalmaz nevet, címet, azonosítót, összeget vagy mérőállást.
- Az adatok 6 óránként frissülnek.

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

Ha minden rendben, küldd újra `confirm: true` értékkel. Ha az MVM az értéket szokatlannak tartja (kisebb az előzőnél vagy kiugróan nagy), a beküldéshez az `allow_unusual: true` is kell. Ha egy helyen több számláló van, egyszerre add meg mindet.

## Fejlesztés

Lásd [AGENTS.md](AGENTS.md). Telepítés: `uv sync --locked`.
