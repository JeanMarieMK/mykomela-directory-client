"""Contrat normalisé, sans dépendance à HFSQL ni aux données des dirigeants."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

class DirectoryModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra='forbid')

class Establishment(DirectoryModel):
    siret: str = Field(pattern=r'^[0-9]{14}$')
    is_head_office: bool = False
    active: bool | None = None
    address: str | None = None
    postal_code: str | None = None
    city: str | None = None
    foreign_country_insee_code: str | None = None
    country_name: str | None = None
    commune_code: str | None = None
    street_address: str | None = None
    commercial_name: str | None = None
    trade_names: tuple[str, ...] = ()
    diffusion_status: str | None = None
    naf: str | None = None

class Company(DirectoryModel):
    source: Literal['recherche_entreprises'] = 'recherche_entreprises'
    siren: str = Field(pattern=r'^[0-9]{9}$')
    name: str | None = None
    legal_name: str | None = None
    active: bool | None = None
    naf: str | None = None
    legal_form_code: str | None = None
    vat_numbers: tuple[str, ...] | None = None
    establishment_count: int | None = Field(default=None,ge=0)
    active_establishment_count: int | None = Field(default=None,ge=0)
    diffusion_status: str | None = None
    retained_siren: str | None = Field(default=None,pattern=r"^[0-9]{9}$")
    head_office: Establishment | None = None
    matching_establishments: tuple[Establishment, ...] = ()
    exact_establishment: Establishment | None = None
    # VAT is returned by DGFiP via the API, never calculated or assumed.
    # No fabricated telephone or email; FE addressing is separate.

class SearchResult(DirectoryModel):
    companies: tuple[Company, ...]
    page: int = Field(ge=1)
    per_page: int = Field(ge=1,le=25)
    total_results: int = Field(ge=0)
    total_pages: int = Field(ge=0)
    # Counts reflect upstream before local exact-match checks.
    warnings: tuple[str, ...] = ()
