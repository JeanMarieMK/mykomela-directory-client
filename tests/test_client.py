import asyncio
import httpx
import pytest
from mykomela_directory import (RechercheEntreprisesClient, DirectoryConfig, InvalidSearch,
    InvalidResponse, DirectoryUnavailable, DirectoryTimeout, RateLimited)
from mykomela_directory.client import normalize_query

SIREN='123456789'
HEAD=SIREN+'00001'
BRANCH=SIREN+'00002'

def row():
    return {'siren':SIREN,'nom_complet':'EXEMPLE SARL','nom_raison_sociale':'EXEMPLE SARL',
        'etat_administratif':'A','nature_juridique':'5499','activite_principale':'47.00A',
        'tva':['FR00123456789'],'nombre_etablissements':3,'nombre_etablissements_ouverts':2,
        'siege':{'siret':HEAD,'etat_administratif':'A','adresse':'1 RUE TEST 97400 SAINT DENIS',
          'code_postal':'97400','commune':'97411','libelle_commune':'SAINT DENIS','numero_voie':'1','type_voie':'RUE','libelle_voie':'TEST'},
        'matching_etablissements':[{'siret':BRANCH,'etat_administratif':'A','adresse':'2 RUE TEST 97600 MAMOUDZOU',
          'code_postal':'97600','commune':'97611','libelle_commune':'MAMOUDZOU'}],
        'dirigeants':[{'nom':'Ne pas exposer'}]}

def response(request, rows=None):
    rows=[row()] if rows is None else rows
    return {'results':rows,'page':int(request.url.params['page']),'per_page':int(request.url.params['per_page']),
            'total_results':len(rows),'total_pages':int(bool(rows))}

async def search(handler,query='Exemple',**kwargs):
    async with RechercheEntreprisesClient(transport=httpx.MockTransport(handler)) as client:
        return await client.search(query,**kwargs)

@pytest.mark.parametrize('value,expected',[('Exemple   SARL','Exemple SARL'),('123 456 789',SIREN),('123 456 789 00002',BRANCH),('001234567','001234567')])
def test_normalize(value,expected): assert normalize_query(value)==expected

@pytest.mark.parametrize('value',['','ab','123','1234567890','A\nB','A'*151,None])
def test_invalid_query(value):
    with pytest.raises(InvalidSearch): normalize_query(value)

def test_search_contract_and_privacy():
    def handler(req):
        assert req.url.host=='recherche-entreprises.api.gouv.fr'
        assert req.url.path=='/search'
        assert req.url.params['q']=='Exemple'
        assert req.url.params['etat_administratif']=='A'
        assert req.url.params['include']=='siege,matching_etablissements,tva'
        assert req.url.params['minimal']=='true'
        assert req.url.params['code_postal']=='97400'
        return httpx.Response(200,json=response(req))
    result=asyncio.run(search(handler,postal_code='97400'))
    c=result.companies[0]
    assert c.head_office.siret==HEAD and c.head_office.is_head_office
    assert c.head_office.street_address=='1 RUE TEST'
    assert c.matching_establishments[0].siret==BRANCH
    assert c.vat_numbers==('FR00123456789',)
    assert c.establishment_count==3
    assert c.exact_establishment is None
    assert 'dirigeants' not in result.model_dump_json()
    assert 'Ne pas exposer' not in result.model_dump_json()

def test_direct_siret_not_head_office():
    def handler(req):
        assert 'etat_administratif' not in req.url.params
        data=response(req); data['per_page']=1
        return httpx.Response(200,json=data)
    result=asyncio.run(search(handler,BRANCH))
    assert result.companies[0].exact_establishment.siret==BRANCH
    assert not result.companies[0].exact_establishment.is_head_office


def test_direct_siren_no_all_establishments():
    def handler(req):
        r=row();r['matching_etablissements']=[]
        return httpx.Response(200,json=response(req,[r]))
    c=asyncio.run(search(handler,SIREN)).companies[0]
    assert c.head_office.siret==HEAD
    assert c.matching_establishments==()
    assert c.establishment_count==3


def test_never_substitute_head_for_missing_siret():
    result=asyncio.run(search(lambda req:httpx.Response(200,json=response(req)),SIREN+'99999'))
    assert not result.companies
    assert 'identifiant_exact_absent' in result.warnings

@pytest.mark.parametrize('active_only',[True,False])
def test_closed_branch(active_only):
    def handler(req):
        r=row();r['matching_etablissements'][0]['etat_administratif']='F'
        return httpx.Response(200,json=response(req,[r]))
    result=asyncio.run(search(handler,BRANCH,active_only=active_only))
    assert len(result.companies)==int(not active_only)
    if active_only: assert 'identifiant_inactif_ou_etat_inconnu' in result.warnings

@pytest.mark.parametrize('kwargs',[{'page':0},{'page':True},{'per_page':26},{'postal_code':'abc'},{'active_only':'true'}])
def test_invalid_params(kwargs):
    with pytest.raises(InvalidSearch): asyncio.run(search(lambda r:pytest.fail('network call'),**kwargs))

@pytest.mark.parametrize('kwargs',[{'postal_code':'97400'},{'page':2}])
def test_identifier_filters(kwargs):
    with pytest.raises(InvalidSearch): asyncio.run(search(lambda r:pytest.fail('network call'),SIREN,**kwargs))


def test_empty():
    result=asyncio.run(search(lambda req:httpx.Response(200,json=response(req,[]))))
    assert not result.companies and result.total_results==0

@pytest.mark.parametrize('bad',[{},[],{'results':[]},{'results':{},'page':1}])
def test_invalid_response(bad):
    with pytest.raises(InvalidResponse): asyncio.run(search(lambda req:httpx.Response(200,json=bad)))


def test_missing_fields_nullable():
    result=asyncio.run(search(lambda req:httpx.Response(200,json=response(req,[{'siren':SIREN}]))))
    c=result.companies[0];assert c.vat_numbers is None and c.head_office is None and c.active is None


def test_inconsistent_establishment():
    def handler(req):
        r=row();r['siege']['siret']='98765432100001'
        return httpx.Response(200,json=response(req,[r]))
    with pytest.raises(InvalidResponse): asyncio.run(search(handler))

@pytest.mark.parametrize('status',[301,400,403,500,503])
def test_http_errors(status):
    with pytest.raises(DirectoryUnavailable): asyncio.run(search(lambda r:httpx.Response(status,headers={'Location':'https://example.invalid'})))


def test_timeout():
    def handler(req): raise httpx.ReadTimeout('sensitive query',request=req)
    with pytest.raises(DirectoryTimeout,match='Délai'): asyncio.run(search(handler))


def test_rate_limit_no_retry_and_cooldown():
    async def run():
        calls=[]
        def handler(req):
            calls.append(req);return httpx.Response(429,headers={'Retry-After':'10'})
        async with RechercheEntreprisesClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(RateLimited) as e: await client.search('Exemple')
            assert e.value.retry_after=='10'
            with pytest.raises(RateLimited): await client.search('Autre société')
            assert len(calls)==1
    asyncio.run(run())


def test_cache_filters_and_immutability():
    async def run():
        calls=[]
        def handler(req): calls.append(req);return httpx.Response(200,json=response(req))
        async with RechercheEntreprisesClient(transport=httpx.MockTransport(handler)) as client:
            a=await client.search('Exemple'); b=await client.search('Exemple')
            assert a is b and len(calls)==1
            with pytest.raises(Exception): a.companies[0].name='Changed'
            await client.search('Exemple',active_only=False)
            assert len(calls)==2
            client.clear_cache();await client.search('Exemple');assert len(calls)==3
    asyncio.run(run())


def test_cache_expiry_and_limit():
    async def run():
        calls=[]
        def handler(req): calls.append(req);return httpx.Response(200,json=response(req))
        async with RechercheEntreprisesClient(DirectoryConfig(cache_ttl=.02,cache_size=1),transport=httpx.MockTransport(handler)) as client:
            await client.search('Exemple');await asyncio.sleep(.03);await client.search('Exemple')
            assert len(calls)==2
            await client.search('Autre société');assert len(client._cache)==1
    asyncio.run(run())


def test_pacing():
    async def run():
        from time import monotonic
        times=[]
        def handler(req): times.append(monotonic());return httpx.Response(200,json=response(req))
        async with RechercheEntreprisesClient(transport=httpx.MockTransport(handler)) as client:
            await asyncio.gather(client.search('Entreprise A'),client.search('Entreprise B'),client.search('Entreprise C'))
        assert len(times)==3 and min(b-a for a,b in zip(times,times[1:]))>=.19
    asyncio.run(run())


def test_pacing_early_wakeup(monkeypatch):
    """The sleep may return early on Windows: check the clock again."""
    import mykomela_directory.client as module
    clock=[100.0]
    waits=[]
    async def early_sleep(delay):
        waits.append(delay)
        clock[0]+=delay/2 if len(waits)==1 else delay
    async def run():
        async with RechercheEntreprisesClient(transport=httpx.MockTransport(
                lambda req: pytest.fail('unexpected HTTP call'))) as client:
            monkeypatch.setattr(module,'monotonic',lambda:clock[0])
            monkeypatch.setattr(module.asyncio,'sleep',early_sleep)
            await client._pace()
            deadline=client._next_request
            await client._pace()
            assert len(waits)>=2
            assert clock[0]>=deadline
    asyncio.run(run())
