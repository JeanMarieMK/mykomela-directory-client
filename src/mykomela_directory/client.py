"""Connecteur public DINUM. Client à partager dans un même event loop."""
import asyncio
import re
from collections import OrderedDict
from dataclasses import dataclass
from time import monotonic
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from math import ceil
from typing import Protocol
import httpx
from pydantic import ValidationError
from .models import Company, Establishment, SearchResult
from .errors import InvalidSearch, InvalidResponse, DirectoryUnavailable, DirectoryTimeout, RateLimited

URL = 'https://recherche-entreprises.api.gouv.fr/search'

@dataclass(frozen=True)
class DirectoryConfig:
    cache_ttl: float = 300
    cache_size: int = 256
    requests_per_second: float = 5
    timeout: float = 10
    def __post_init__(self):
        if not (0 <= self.cache_ttl <= 3600 and 1 <= self.cache_size <= 10000
                and 0 < self.requests_per_second <= 5 and 0 < self.timeout <= 60):
            raise ValueError('Configuration annuaire invalide')

class CompanyDirectory(Protocol):
    async def search(self, query: str, *, page: int = 1, per_page: int = 20,
                     active_only: bool = True, postal_code: str | None = None) -> SearchResult: ...


def normalize_query(query: str) -> str:
    if not isinstance(query,str) or any(ord(c)<32 or ord(c)==127 for c in query):
        raise InvalidSearch('Recherche invalide')
    if len(query)>150:
        raise InvalidSearch('Recherche trop longue')
    query=' '.join(query.split())
    if re.fullmatch(r'[0-9 .-]+',query):
        digits=re.sub(r'[^0-9]','',query)
        if len(digits) not in (9,14):
            raise InvalidSearch('SIREN : 9 chiffres ; SIRET : 14 chiffres')
        return digits
    if not 3 <= len(query) <= 150:
        raise InvalidSearch('Saisissez entre 3 et 150 caractères')
    return query


def _text(value):
    return value.strip() or None if isinstance(value,str) else None


def _active(value, inactive):
    return True if value=='A' else False if value==inactive else None


def _strings(value):
    if value is None: return None
    if not isinstance(value,list) or any(not isinstance(v,str) for v in value):
        raise InvalidResponse('Liste de valeurs annuaire invalide')
    return tuple(dict.fromkeys(v.strip() for v in value if v.strip()))


def _establishment(row, siren, *, head=False):
    if not isinstance(row,dict):
        raise InvalidResponse('Établissement invalide')
    siret=row.get('siret')
    if not isinstance(siret,str) or not re.fullmatch(r'[0-9]{14}',siret) or not siret.startswith(siren):
        raise InvalidResponse('SIRET incohérent dans la réponse')
    # The API can expose foreign addresses. Never infer France from the query.
    country=_text(row.get('code_pays_etranger'))
    country_name=_text(row.get('libelle_pays_etranger'))
    if not country_name and not country and _text(row.get('code_postal')) and _text(row.get('commune')):
        country_name='France'
    # Detailed street components exist mainly on the seat object; never
    # derive a street address by cutting the complete postal address.
    street=None
    if _text(row.get('libelle_voie')):
        street=' '.join(filter(None,(_text(row.get(k)) for k in ('numero_voie','indice_repetition','type_voie','libelle_voie'))))
    return Establishment(siret=siret,is_head_office=head or row.get('est_siege') is True,
        active=_active(row.get('etat_administratif'),'F'),address=_text(row.get('adresse')),
        postal_code=_text(row.get('code_postal')),city=_text(row.get('libelle_commune')),
        foreign_country_insee_code=country,country_name=country_name,commune_code=_text(row.get('commune')),
        street_address=street,commercial_name=_text(row.get('nom_commercial')),
        trade_names=_strings(row.get('liste_enseignes')) or (),
        diffusion_status=_text(row.get('statut_diffusion_etablissement')),naf=_text(row.get('activite_principale')))


def _company(row, query):
    if not isinstance(row,dict):
        raise InvalidResponse('Entreprise invalide')
    siren=row.get('siren')
    if not isinstance(siren,str) or not re.fullmatch(r'[0-9]{9}',siren):
        raise InvalidResponse('SIREN invalide dans la réponse')
    head=_establishment(row['siege'],siren,head=True) if row.get('siege') else None
    matches=row.get('matching_etablissements')
    if matches is None: matches=[]
    if not isinstance(matches,list):
        raise InvalidResponse('Liste des établissements invalide')
    establishments={}
    for item in matches:
        e=_establishment(item,siren,head=bool(head and item.get('siret')==head.siret) if isinstance(item,dict) else False)
        establishments[e.siret]=e
    if head and head.siret in establishments:
        establishments[head.siret]=head
    exact=None
    if len(query)==14 and query.isascii() and query.isdigit():
        exact=head if head and head.siret==query else establishments.get(query)
    return Company(siren=siren,name=_text(row.get('nom_complet')) or _text(row.get('nom_raison_sociale')),
        legal_name=_text(row.get('nom_raison_sociale')),active=_active(row.get('etat_administratif'),'C'),
        naf=_text(row.get('activite_principale')),legal_form_code=_text(row.get('nature_juridique')),
        vat_numbers=_strings(row.get('tva')),establishment_count=row.get('nombre_etablissements'),
        active_establishment_count=row.get('nombre_etablissements_ouverts'),
        diffusion_status=_text(row.get('statut_diffusion')),retained_siren=_text(row.get('siren_conserve')),
        head_office=head,matching_establishments=tuple(establishments.values()),exact_establishment=exact)


def parse_response(data, query, page, per_page, *, active_only=True):
    try:
        if not isinstance(data,dict) or not isinstance(data.get('results'),list):
            raise InvalidResponse('Réponse annuaire invalide')
        exact=query.isascii() and query.isdigit()
        if len(data['results'])>per_page:
            raise InvalidResponse('Pagination incohérente')
        for field in ('page','per_page','total_results','total_pages'):
            if type(data.get(field)) is not int:
                raise InvalidResponse('Pagination absente ou invalide')
        if data['page']!=page or (not exact and data['per_page']!=per_page) or data['total_results']<len(data['results']):
            raise InvalidResponse('Pagination incohérente')
        companies=tuple(_company(row,query) for row in data['results'])
        warnings=[]
        if exact:
            matched=tuple(c for c in companies if c.siren==query[:9] and (len(query)==9 or c.exact_establishment is not None))
            if companies and not matched:
                warnings.append('identifiant_exact_absent')
            companies=matched
            if active_only:
                active=tuple(c for c in companies if c.active is True and (len(query)==9 or c.exact_establishment.active is True))
                if len(active)!=len(companies): warnings.append('identifiant_inactif_ou_etat_inconnu')
                companies=active
        if len({c.siren for c in companies})!=len(companies):
            raise InvalidResponse('SIREN dupliqué dans les résultats')
        return SearchResult(companies=companies,page=page,per_page=data['per_page'],
                            total_results=data['total_results'],total_pages=data['total_pages'],warnings=tuple(warnings))
    except (ValidationError, TypeError, KeyError) as exc:
        raise InvalidResponse('Structure de réponse annuaire invalide') from None


class RechercheEntreprisesClient:
    def __init__(self, config: DirectoryConfig | None = None, *, transport: httpx.AsyncBaseTransport | None = None):
        self.config=config or DirectoryConfig()
        self._http=httpx.AsyncClient(timeout=self.config.timeout,follow_redirects=False,trust_env=False,
            transport=transport,headers={'Accept':'application/json','User-Agent':'myKomela-directory-client/0.1.0'})
        self._cache=OrderedDict()
        self._lock=asyncio.Lock()
        self._next_request=0.0
        self._blocked_until=0.0
        self._slots=asyncio.Semaphore(5)

    async def __aenter__(self): return self
    async def __aexit__(self,*args): await self.aclose()
    async def aclose(self):
        self._cache.clear()
        await self._http.aclose()

    def clear_cache(self): self._cache.clear()

    async def _pace(self):
        async with self._lock:
            while (remaining := self._next_request - monotonic()) > 0:
                await asyncio.sleep(max(remaining, 0.001))
            if monotonic()<self._blocked_until:
                raise RateLimited(str(max(1,int(self._blocked_until-monotonic()+1))))
            self._next_request=monotonic()+1/self.config.requests_per_second

    async def search(self, query: str, *, page: int = 1, per_page: int = 20,
                     active_only: bool = True, postal_code: str | None = None) -> SearchResult:
        q=normalize_query(query)
        if type(page) is not int or not 1<=page<=1000 or type(per_page) is not int or not 1<=per_page<=25:
            raise InvalidSearch('Pagination invalide')
        if type(active_only) is not bool:
            raise InvalidSearch('Filtre actif invalide')
        if postal_code is not None and (not isinstance(postal_code,str) or not re.fullmatch(r'[0-9]{5}',postal_code)):
            raise InvalidSearch('Code postal invalide')
        exact=q.isascii() and q.isdigit()
        if exact and (postal_code is not None or page!=1):
            raise InvalidSearch('Recherche directe : page 1, sans filtre postal')
        params={'q':q,'page':page,'per_page':per_page,'minimal':'true','include':'siege,matching_etablissements,tva'}
        if active_only and not exact: params['etat_administratif']='A'
        if postal_code: params['code_postal']=postal_code
        key=(tuple(params.items()),active_only)
        cached=self._cache.get(key)
        if cached and cached[0]>monotonic():
            self._cache.move_to_end(key)
            return cached[1]
        if cached: self._cache.pop(key,None)
        async with self._slots:
            await self._pace()
            try:
                response=await self._http.get(URL,params=params)
            except httpx.TimeoutException:
                raise DirectoryTimeout('Délai de réponse annuaire dépassé') from None
            except httpx.HTTPError:
                raise DirectoryUnavailable('Annuaire temporairement inaccessible') from None
            if response.status_code==429:
                raw=response.headers.get('Retry-After','')
                seconds=60
                try:
                    if raw.isascii() and raw.isdigit() and len(raw)<=12:
                        seconds=int(raw)
                    elif raw:
                        dt=parsedate_to_datetime(raw)
                        if dt.tzinfo is not None:
                            seconds=ceil((dt-datetime.now(timezone.utc)).total_seconds())
                except (ValueError,TypeError,OverflowError): pass
                self._blocked_until=max(self._blocked_until,monotonic()+max(1,seconds))
                raise RateLimited(str(max(1,seconds)))
            if response.status_code!=200:
                raise DirectoryUnavailable(f'Annuaire inaccessible (HTTP {response.status_code})')
            try: data=response.json()
            except ValueError: raise InvalidResponse('Réponse JSON invalide') from None
            result=parse_response(data,q,page,per_page,active_only=active_only)
            if self.config.cache_ttl:
                self._cache[key]=(monotonic()+self.config.cache_ttl,result)
                self._cache.move_to_end(key)
                while len(self._cache)>self.config.cache_size: self._cache.popitem(last=False)
            return result
