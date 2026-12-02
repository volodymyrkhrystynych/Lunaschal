# Chaos Gacha entries

These five lists are **Bronzdeck's Chaos Gacha**, copied verbatim from
<https://github.com/Bronzdeck/ChaosGacha> (`gachafiles/`, master at
`17a95b2`, July 2026). All entries and descriptions are Bronzdeck's work.

The original project is GPL-3.0, and its README says the lists may be used
"on your own works and projects as long as [you] give appropriate credits".
Lunaschal credits it in the Gacha screen and here. Bronzdeck is on AO3,
Questionable Questing and Webnovel, and at <https://patreon.com/BronzDeck>.

`backend/writing/gacha.py` reads these files. It is our own code and does not
copy the original app, but it rolls by the same rules (ticket rarity windows,
weight 4^-|avg − rarity|, then an entry within ±0.2) so a result feels the same.

To update, re-download the five `gachafiles/*.txt` from upstream and record
the new commit above. The parser accepts CRLF, a missing `#`, and `6,8` for 6.8.
