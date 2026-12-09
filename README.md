# myKomela Directory Client — 0.1.0

Bibliothèque Python asynchrone de consultation d'annuaires d'entreprises, indépendante de WEBDEV, HFSQL et de Notes de frais. Phase 4.3.2/4.3.3 : premier connecteur DINUM. Le connecteur SUPER PDP est prévu ultérieurement, non implémenté.

## Installation locale (Windows PowerShell)

Python 3.12+ et uv requis. Depuis le répertoire du projet :

```powershell
uv sync --extra dev
uv run python -m pytest -q
```

La suite utilise uniquement httpx.MockTransport : pas d'appel réseau. 41 tests exécutés avec Python 3.13.5, httpx 0.28.1 et Pydantic 2.13.5 dans l'environnement de création. Python 3.12 et l'installation uv restent à vérifier sur le poste cible.

## Essais réels en lecture seule

```powershell
uv run mykomela-directory "La Poste" --per-page 3
uv run mykomela-directory "356000000"
uv run mykomela-directory "35600000000048" --include-closed
uv run mykomela-directory "boulangerie" --postal-code 97400 --per-page 5
```

Ces recherches publiques servent de vérification du contrat, sans présumer du résultat ou de l'état administratif actuel des établissements. `--include-closed` permet d'identifier les fournisseurs historiques. Aucun fichier de facture, token utilisateur ou identifiant de session myKomela n'est envoyé.

## Utilisation Python

```python
import asyncio
from mykomela_directory import RechercheEntreprisesClient, DirectoryConfig

async def main():
    async with RechercheEntreprisesClient(DirectoryConfig()) as directory:
        result = await directory.search('La Poste', per_page=5)
        for company in result.companies:
            print(company.siren, company.name, company.vat_numbers)
            if company.head_office:
                print(company.head_office.siret, company.head_office.address)
        print(result.total_results, result.warnings)

asyncio.run(main())
```

Dans FastAPI, créer une instance pendant le lifespan de chaque processus, la réutiliser et appeler `aclose()` en fin de vie. Ne pas recréer le client pour chaque frappe. `CompanyDirectory` est un protocole de recherche administrative ; l'adressage FE nécessitera un contrat distinct, qui n'est pas encore implémenté.

## Contrat et limites

- Source : https://recherche-entreprises.api.gouv.fr/search
- Documentation : https://recherche-entreprises.api.gouv.fr/docs/ ; https://recherche-entreprises.api.gouv.fr/openapi.json
- Recherche par texte (3–150 caractères), SIREN (9 chiffres), SIRET (14 chiffres). Les identifiants restent des chaînes. La validation porte sur leur format, pas sur leur existence ni leur clé de contrôle.
- `active_only=True` : filtre légal en recherche textuelle. En recherche directe, l'API ignore les filtres usuels ; le client vérifie localement l'identifiant et l'état actif, y compris celui de l'établissement exact dans le cas d'un SIRET. Les filtres postaux et les pages autres que 1 sont refusés pour une recherche directe. Utiliser `active_only=False` pour consulter les entreprises cessées ou établissements fermés.
- `matching_establishments` n'est pas une liste exhaustive. Une recherche par SIREN peut ne retourner que le siège ; une recherche par SIRET ne substitue jamais le siège à l'établissement demandé. `exact_establishment` n'est renseigné que si le SIRET correspond exactement. Les champs `total_results` et `total_pages` reflètent le comptage du fournisseur, avant les contrôles locaux ; les avertissements distinguent un identifiant non retrouvé dans la réponse et un identifiant inactif ou d'état inconnu.
- `vat_numbers` provient du champ `tva` documenté comme liste de numéros français actifs de la DGFiP. `None` signifie non fourni ; une liste vide n'établit pas à elle seule une exonération. Aucun calcul de TVA, aucune validation VIES et aucune hypothèse de régime fiscal. Cela importe pour La Réunion et Mayotte.
- `address` est l'adresse complète de l'API. `street_address` est un assemblage des éléments disponibles de la voie, pas une adresse complète garantie. Les champs de pays ne sont pas un mapping ISO pour les DOM ; ne pas créer automatiquement d'identifiants de pays HFSQL à partir du libellé. Certaines adresses sont masquées ou non diffusées.
- `minimal=true` et `include=siege,matching_etablissements,tva` ; les données des dirigeants ne sont ni normalisées, ni conservées dans le cache. Pas de stockage permanent ni journalisation des données de recherche par la bibliothèque. Le cache conserve temporairement les termes recherchés et les résultats normalisés en RAM.
- HTTP HTTPS vers un hôte fixe, validation TLS, pas de redirection ni d'utilisation implicite des proxies de l'environnement. Timeout HTTP 10 s (par phase de transport, pas une borne globale d'attente).
- Cache TTL 300 s, 256 entrées, 5 départs de requêtes/seconde par instance, concurrence maximale de 5. Cache en mémoire, non partagé entre processus. Pas de nouvelle tentative automatique ; en cas de 429, blocage temporaire des nouveaux appels selon Retry-After (60 s par défaut si non interprétable). Les réponses en cache restent disponibles.
- Limites officielles : 7 requêtes/s par IP et 30 requêtes/s par ASN ; débit non garanti. Avant déploiement SaaS : prévoir limiteur distribué, règles d'accès côté backend, protection des données et réglage des quotas.

## GitHub

Créer un dépôt privé vide `JeanMarieMK/mykomela-directory-client` (sans README généré, licence ni .gitignore). Puis, depuis le répertoire extrait :

```powershell
git init -b main
git add .
git commit -m "feat: initial directory client v0.1.0"
git remote add origin https://github.com/JeanMarieMK/mykomela-directory-client.git
git push -u origin main
```

Ne pas écraser un dépôt existant. Si le dépôt a déjà un historique, cloner d'abord le dépôt et intégrer les fichiers dans la copie locale. Une fois le dépôt publié, autoriser le connecteur GitHub à y accéder pour les prochaines modifications.

## Intégration future

Notes de frais : nouvelle route GET authentifiée et locale de recherche administrative ; appel de cette bibliothèque uniquement côté serveur ; affichage des entreprises et établissements dans l'onglet « Annuaire entreprises » ; choix explicite avant création d'un Tiers. L'intégration frontend/backend n'est pas livrée dans cette version autonome. SUPER PDP, droits OAuth, recherche automatique OCR et création HFSQL restent à développer.
