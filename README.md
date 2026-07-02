# HA Eau de Marseille

Intégration Home Assistant (custom component, installable via [HACS](https://hacs.xyz))
qui importe la consommation d'eau (Eau de Marseille Métropole / SEMM) dans les
statistiques de Home Assistant, à la manière de
[ha-linky](https://github.com/bokub/ha-linky).

Tout se passe **à l'intérieur de Home Assistant** : les statistiques sont
écrites directement via le recorder (`async_add_external_statistics`).

## Données importées

| Statistique | Unité | Description |
|-------------|-------|-------------|
| `eaudemarseille:<contrat>` | L | Consommation journalière en litres (cumulative) |
| `eaudemarseille:<contrat>_cost` | € | Coût journalier (si prix au m³ configuré) |

Les statistiques sont disponibles dans le dashboard Énergie de HA (section Eau)
et dans les graphiques d'historique.

## Prérequis

- Compte espace client : https://espaceclients.eaudemarseille-metropole.fr
- Télérelevé activé

## Installation

### Via HACS (dépôt custom)

1. HACS > ⋮ > **Dépôts personnalisés**
2. URL : `https://github.com/a-legrand/ha-eaudemarseille`, catégorie **Intégration**
3. Installer « Eau de Marseille », puis **redémarrer** Home Assistant

### Configuration

**Paramètres > Appareils et services > Ajouter une intégration > Eau de Marseille**

| Champ | Requis | Description |
|-------|--------|-------------|
| Identifiant | oui | Email de l'espace client SEMM |
| Mot de passe | oui | Mot de passe |
| Prix au m³ (€) | non | Pour le calcul du coût |
| Nom affiché | non | Défaut : « Eau de Marseille » |

## Fonctionnement

1. Au premier ajout : importe jusqu'à 3 ans d'historique journalier
2. Ensuite : synchronise les nouveaux jours depuis la dernière statistique connue
3. Synchro automatique quotidienne à 6h et 14h

### Service `eaudemarseille.reset`

Supprime toutes les statistiques importées puis réimporte l'historique depuis
zéro (utile en cas de métadonnées corrompues).

## API SEMM

Utilise l'API reverse-engineerée de l'espace client SEMM (SOMEI).

### Authentification (2 étapes)

```
1. POST /webapi/Acces/generateToken → app token
2. POST /webapi/Utilisateur/authentification → user token
```

### Données

```
GET /webapi/Consommation/listeConsommationsInstanceAlerteChart/{contrat}/{startTs}/{endTs}/JOURNEE/true
→ { consommations: [{ dateReleve, volumeConsoEnLitres, volumeConsoEnM3, valeurIndex }] }
```

## Test API (dev)

```bash
pip install aiohttp
python3 test_api.py <identifiant> <mot_de_passe>
```
