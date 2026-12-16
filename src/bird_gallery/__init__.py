"""Local Bird Gallery desktop application & optional GPU AI engine (PEP 562 lazy exports)."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

__version__ = "1.2.0"

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "CatalogService": ("bird_gallery.catalog", "CatalogService"),
    "FieldGuideOverview": ("bird_gallery.catalog", "FieldGuideOverview"),
    "PersonalChecklistService": ("bird_gallery.checklists", "PersonalChecklistService"),
    "CityEntry": ("bird_gallery.china_regions", "CityEntry"),
    "gcj02_to_wgs84": ("bird_gallery.china_regions", "gcj02_to_wgs84"),
    "infer_province_city": ("bird_gallery.china_regions", "infer_province_city"),
    "list_cities": ("bird_gallery.china_regions", "list_cities"),
    "list_provinces": ("bird_gallery.china_regions", "list_provinces"),
    "wgs84_to_gcj02": ("bird_gallery.china_regions", "wgs84_to_gcj02"),
    "BioClipClassifier": ("bird_gallery.classifier", "BioClipClassifier"),
    "SpeciesClassifier": ("bird_gallery.classifier", "SpeciesClassifier"),
    "EngineConfig": ("bird_gallery.config", "EngineConfig"),
    "GalleryDatabase": ("bird_gallery.db", "GalleryDatabase"),
    "BirdDetector": ("bird_gallery.detector", "BirdDetector"),
    "RawDetection": ("bird_gallery.detector", "RawDetection"),
    "YoloBirdDetector": ("bird_gallery.detector", "YoloBirdDetector"),
    "EBirdLocationService": ("bird_gallery.ebird", "EBirdLocationService"),
    "ArchiveExporter": ("bird_gallery.exporter", "ArchiveExporter"),
    "Album": ("bird_gallery.models", "Album"),
    "BirdDetection": ("bird_gallery.models", "BirdDetection"),
    "BirdingChecklist": ("bird_gallery.models", "BirdingChecklist"),
    "ChecklistItem": ("bird_gallery.models", "ChecklistItem"),
    "EBirdHotspot": ("bird_gallery.models", "EBirdHotspot"),
    "ExifMetadata": ("bird_gallery.models", "ExifMetadata"),
    "ExportItem": ("bird_gallery.models", "ExportItem"),
    "ExportReport": ("bird_gallery.models", "ExportReport"),
    "FavoriteLocation": ("bird_gallery.models", "FavoriteLocation"),
    "FieldGuideSpeciesCard": ("bird_gallery.models", "FieldGuideSpeciesCard"),
    "FilterQuery": ("bird_gallery.models", "FilterQuery"),
    "PhotoRecord": ("bird_gallery.models", "PhotoRecord"),
    "ReviewStatus": ("bird_gallery.models", "ReviewStatus"),
    "ScanSummary": ("bird_gallery.models", "ScanSummary"),
    "SpeciesPrediction": ("bird_gallery.models", "SpeciesPrediction"),
    "BirdGalleryPipeline": ("bird_gallery.pipeline", "BirdGalleryPipeline"),
    "compute_sharpness_metrics": ("bird_gallery.quality", "compute_sharpness_metrics"),
    "ReviewService": ("bird_gallery.review", "ReviewService"),
    "TaxonEntry": ("bird_gallery.taxonomy", "TaxonEntry"),
    "TaxonomyMapper": ("bird_gallery.taxonomy", "TaxonomyMapper"),
    "APP_VERSION": ("bird_gallery.updater", "APP_VERSION"),
}

if TYPE_CHECKING:
    from bird_gallery.catalog import CatalogService, FieldGuideOverview
    from bird_gallery.checklists import PersonalChecklistService
    from bird_gallery.china_regions import (
        CityEntry,
        gcj02_to_wgs84,
        infer_province_city,
        list_cities,
        list_provinces,
        wgs84_to_gcj02,
    )
    from bird_gallery.classifier import BioClipClassifier, SpeciesClassifier
    from bird_gallery.config import EngineConfig
    from bird_gallery.db import GalleryDatabase
    from bird_gallery.detector import BirdDetector, RawDetection, YoloBirdDetector
    from bird_gallery.ebird import EBirdLocationService
    from bird_gallery.exporter import ArchiveExporter
    from bird_gallery.models import (
        Album,
        BirdDetection,
        BirdingChecklist,
        ChecklistItem,
        EBirdHotspot,
        ExifMetadata,
        ExportItem,
        ExportReport,
        FavoriteLocation,
        FieldGuideSpeciesCard,
        FilterQuery,
        PhotoRecord,
        ReviewStatus,
        ScanSummary,
        SpeciesPrediction,
    )
    from bird_gallery.pipeline import BirdGalleryPipeline
    from bird_gallery.quality import compute_sharpness_metrics
    from bird_gallery.review import ReviewService
    from bird_gallery.taxonomy import TaxonEntry, TaxonomyMapper
    from bird_gallery.updater import APP_VERSION


def __getattr__(name: str):
    target = _LAZY_EXPORTS.get(name)
    if target is not None:
        mod_name, attr_name = target
        val = getattr(import_module(mod_name), attr_name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = sorted([*list(_LAZY_EXPORTS.keys()), "__version__"])
