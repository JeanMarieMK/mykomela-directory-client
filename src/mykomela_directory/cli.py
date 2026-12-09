import argparse
import asyncio
import sys
from .client import RechercheEntreprisesClient
from .errors import DirectoryError

async def run(args):
    async with RechercheEntreprisesClient() as client:
        result=await client.search(args.query,page=args.page,per_page=args.per_page,
            active_only=not args.include_closed,postal_code=args.postal_code)
        print(result.model_dump_json(indent=2))

def main():
    parser=argparse.ArgumentParser(description='Recherche en lecture seule dans l’annuaire public des entreprises')
    parser.add_argument('query')
    parser.add_argument('--page',type=int,default=1)
    parser.add_argument('--per-page',type=int,default=20)
    parser.add_argument('--postal-code')
    parser.add_argument('--include-closed',action='store_true')
    args=parser.parse_args()
    try: asyncio.run(run(args))
    except DirectoryError as exc:
        print(str(exc),file=sys.stderr)
        raise SystemExit(1) from None

if __name__=='__main__': main()
