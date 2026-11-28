"""Model catalog browsing endpoints."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.db import get_current_user, get_db
from backend.app.core.logging import copy_request_id_context, restore_request_id_context
from backend.app.models.intelligence.model_catalog import ModelCatalog, ModelVariant
from backend.app.models.interaction.user import User
from backend.app.schemas.intelligence.model import (
    AutocompleteResponse,
    CatalogSourceStatusResponse,
    FamilySummary,
    FamilyVariant,
    FamilyVariantsResponse,
    HardwareInfoResponse,
    InferenceConfigResponse,
    ModelComparisonResponse,
    ModelDetailResponse,
    ModelFamiliesResponse,
    ModelListResponse,
    ModelSearchResponse,
    RecommendedModelsAllResponse,
    RecommendedModelsSingleResponse,
    RefreshCatalogResponse,
    WorkloadRecommendations,
)
from backend.app.services.awareness.hardware import detect_hardware as _detect_hardware_full
from backend.app.services.intelligence.llm.manager import LLMManager, llm_manager
from backend.app.services.intelligence.model_comparison import ModelComparisonService
from backend.app.services.intelligence.model_search import ModelSearchService

logger = logging.getLogger(__name__)

router = APIRouter()

# A catalog refresh scrapes the model library (hundreds of network calls).
# Only one may run at a time — repeated refreshes used to pile up and slow
# the whole backend down.
_refresh_lock = asyncio.Lock()


@router.get("/models", response_model=ModelListResponse)
async def list_models(
    model_type: str | None = None,
    downloaded_only: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List models from the unified Ollama catalog and available providers."""
    from backend.app.services.intelligence.ollama_catalog import get_ollama_catalog

    catalog_models, source_status = await get_ollama_catalog()

    available_models = await llm_manager.list_all_models()
    available_names = {m.name for m in available_models}

    catalog: list[dict[str, Any]] = []
    for model in catalog_models:
        name = model.get("name", "")
        base = name.split(":")[0]

        size_bytes = model.get("size", model.get("size_bytes", 0)) or 0

        # Skip models with no downloadable size (cloud-only without local variant)
        if size_bytes <= 0:
            continue

        # Pull family, parameter_size, quantization from seed/live data
        family = model.get("family", "")
        param_size = model.get("parameter_size", "")

        # Skip models with no parameter count (cloud-only or incomplete data)
        # Prefer param count from model name (e.g. "qwen3:8b" → 8B) over seed data
        param_count = _guess_param_count(name) or _guess_param_count(param_size or base)
        if param_count is None:
            continue

        inferred_type = _infer_model_type(model)
        if model_type and inferred_type != model_type:
            continue

        downloaded = name in available_names or base in available_names

        quantization = model.get("quantization", model.get("quantization_level", ""))
        cap = model.get("capabilities", [])
        if not cap:
            cap = ["chat"]
        # Normalize seed catalog capabilities (["completion"] → ["chat"])
        if cap == ["completion"]:
            cap = ["chat"]

        # Build meaningful description
        desc = model.get("description", "")
        if not desc or desc.startswith("Ollama model:"):
            size_gb = size_bytes / (1024**3)
            # Use param_count (from name) instead of seed param_size
            if param_count >= 1:
                pc_str = f"{param_count:.1f}B" if param_count % 1 else f"{int(param_count)}B"
            else:
                pc_str = f"{param_count * 1000:.0f}M"
            desc = f"{pc_str} parameter model ({size_gb:.1f} GB)"
            if family:
                desc += f" from {family} family"

        catalog.append(
            {
                "name": name,
                "display_name": name.replace("-", " ").title(),
                "provider": "ollama",
                "model_type": inferred_type,
                "family": family,
                "parameter_count": param_count,
                "parameter_size": param_size,
                "quantization": quantization,
                "embedding_dim": model.get("embedding_dim"),
                "size_bytes": size_bytes,
                "context_length": model.get("context_length", 4096),
                "capabilities": cap,
                "description": desc,
                "downloaded": downloaded,
                "hardware_requirements": _estimate_hardware(size_bytes),
            }
        )

    return {
        "models": catalog,
        "total_count": len(catalog),
        "downloaded_count": sum(1 for m in catalog if m.get("downloaded")),
        "available_from_providers": [
            {
                "name": m.name,
                "size_bytes": m.size_bytes,
                "context_length": m.context_length,
                "capabilities": m.capabilities,
            }
            for m in available_models
        ],
        "type_counts": _compute_type_counts(catalog),
        "size_counts": _compute_size_counts(catalog),
        "catalog_status": CatalogSourceStatusResponse(**source_status.to_dict()),
    }


@router.post("/models/refresh", response_model=RefreshCatalogResponse)
async def refresh_catalog(
    current_user: User = Depends(get_current_user),
):
    """Force-refresh the Ollama model catalog from live sources.

    Scrapes ollama.com/library for latest model families/tags,
    then probes cloud + local + registry APIs for full metadata.
    Runs in background — returns immediately with status.
    """
    from backend.app.services.intelligence.ollama_catalog import get_catalog_service

    async def _do_refresh() -> None:
        try:
            # Step 1: Re-scrape library.json (latest model families + tags)
            from backend.app.services.intelligence.library_scraper import scrape_library_background

            await scrape_library_background()
            logger.info("Library scrape complete")
        except Exception as e:
            logger.warning("Library scrape failed: %s", e)

        try:
            # Step 2: Force-refresh full catalog (cloud + local + registry)
            service = get_catalog_service()
            models, status = await service.fetch_catalog(force_refresh=True)
            logger.info("Catalog refresh complete: %d models", len(models))
        except Exception as e:
            logger.error("Catalog refresh failed: %s", e)
        finally:
            _refresh_lock.release()

    if _refresh_lock.locked():
        return {
            "status": "refreshing",
            "message": "A catalog refresh is already running.",
            "total_models": None,
            "source_status": None,
        }

    await _refresh_lock.acquire()
    ctx = copy_request_id_context()
    async def _wrapped() -> Any:
        restore_request_id_context(ctx)
        await _do_refresh()
    asyncio.create_task(_wrapped())

    return {
        "status": "refreshing",
        "message": "Catalog refresh started in background. Models will update within a few minutes.",
        "total_models": None,
        "source_status": None,
    }


@router.get("/models/recommended", response_model=None)
async def recommended_models(
    workload: str | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return hardware-appropriate model recommendations."""
    from backend.app.services.awareness.hardware import detect_hardware as detect_hw
    from backend.app.services.intelligence.recommendation import WORKLOADS, RecommendationEngine

    hardware = detect_hw()
    engine = RecommendationEngine(hardware)

    from backend.app.services.intelligence.model_catalog import CatalogueManager

    catalogue_mgr = CatalogueManager(db)
    all_models = catalogue_mgr.get_all_catalogue()

    if workload and workload in WORKLOADS:
        recs = engine.recommend_for_workload(workload, all_models)
        return RecommendedModelsSingleResponse(
            hardware=hardware.to_dict(),
            workload=workload,
            recommendations=_format_recommendations(recs),  # type: ignore[arg-type]
        )
    else:
        all_recs = engine.recommend_all(all_models)
        formatted = {}
        for wl_id, recs in all_recs.items():
            formatted[wl_id] = WorkloadRecommendations(
                label=WORKLOADS[wl_id]["label"],  # type: ignore[arg-type]
                description=WORKLOADS[wl_id]["description"],  # type: ignore[arg-type]
                recommendations=_format_recommendations(recs),  # type: ignore[arg-type]
            )
        return RecommendedModelsAllResponse(
            hardware=hardware.to_dict(),
            workloads=formatted,
        )


@router.get("/models/hardware", response_model=HardwareInfoResponse)
async def detect_hardware(
    current_user: User = Depends(get_current_user),
):
    """Detect system hardware for model recommendations."""
    return _detect_hardware()


@router.get("/models/search", response_model=ModelSearchResponse)
async def search_models(
    q: str = "",
    capabilities: str | None = None,
    min_params: float | None = None,
    max_params: float | None = None,
    provider: str | None = None,
    family: str | None = None,
    sort: str = "relevance",
    limit: int = 50,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Search models by query and filters."""
    try:
        service = ModelSearchService(db)
        cap_list = [c.strip() for c in capabilities.split(",")] if capabilities else None

        if q:
            models = service.search(q, limit=limit)
        else:
            models = service.filter(
                capabilities=cap_list,
                min_params=min_params,
                max_params=max_params,
                provider=provider,
                family=family,
                sort=sort,
                limit=limit,
            )

        return {
            "models": [
                {
                    "model_id": m.model_id,
                    "display_name": m.display_name,
                    "family": m.family,
                    "provider": m.provider,
                    "parameter_count": m.parameter_count,
                    "architecture": m.architecture,
                    "context_length": m.context_length_default,
                    "capabilities": m.capabilities or [],
                    "description": m.description,
                    "tags": m.tags or [],
                }
                for m in models
            ],
            "total_count": len(models),
        }
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid input")
    except Exception as e:
        logger.error("search_failed: %s", str(e))
        raise HTTPException(status_code=500, detail="Internal server error")


@router.post("/models/compare", response_model=ModelComparisonResponse)
async def compare_models(
    model_ids: list[str],
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Compare 2-5 models side-by-side."""
    try:
        if len(model_ids) < 2:
            raise HTTPException(status_code=400, detail="At least 2 model IDs required")
        if len(model_ids) > 5:
            raise HTTPException(status_code=400, detail="At most 5 model IDs allowed")

        models = []
        for mid in model_ids:
            m = db.execute(select(ModelCatalog).where(ModelCatalog.model_id == mid)).scalar_one_or_none()
            if not m:
                raise HTTPException(status_code=404, detail=f"Model {mid} not found")
            models.append(m)

        service = ModelComparisonService()
        result = service.compare(models)

        return {
            "models": result.models,
            "winner_model": result.winner_model,
            "dimension_wins": result.dimension_wins,
            "dimensions": [
                {
                    "dimension": d.dimension,
                    "display_name": d.display_name,
                    "values": d.values,
                    "winner": d.winner,
                    "higher_is_better": d.higher_is_better,
                }
                for d in result.dimensions
            ],
            "summary": result.summary,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error("compare_failed: %s", str(e))
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/models/autocomplete", response_model=AutocompleteResponse)
async def autocomplete_models(
    q: str = "",
    limit: int = 10,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Autocomplete model names."""
    try:
        service = ModelSearchService(db)
        suggestions = service.autocomplete(q, limit=limit)
        return {"suggestions": suggestions}
    except Exception as e:
        logger.error("autocomplete_failed: %s", str(e))
        raise HTTPException(status_code=500, detail="Internal server error")


@router.get(
    "/models/families",
    response_model=ModelFamiliesResponse,
    summary="Get models grouped by family",
)
async def get_model_families(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get all model families with their default variants."""
    catalog_entries = db.execute(select(ModelCatalog)).scalars().all()

    # Get all variants, grouped by model_catalog_id
    all_variants = db.execute(select(ModelVariant)).scalars().all()
    variants_by_catalog: dict[int, list[ModelVariant]] = {}
    for v in all_variants:
        variants_by_catalog.setdefault(v.model_catalog_id, []).append(v)

    # Get downloaded model names
    try:
        available = await llm_manager.list_all_models()
        available_names = {m.name for m in available}
    except Exception:
        available_names = set()

    # Group catalog entries by family
    families: dict[str, list[ModelCatalog]] = {}
    for entry in catalog_entries:
        families.setdefault(entry.family or "unknown", []).append(entry)

    family_summaries: list[FamilySummary] = []
    for family_name, entries in families.items():
        # Collect all capabilities across entries
        all_caps: set[str] = set()
        for e in entries:
            if e.capabilities:
                all_caps.update(e.capabilities)

        # Build variants for this family from DB variants
        family_variants: list[FamilyVariant] = []
        for entry in entries:
            variants = variants_by_catalog.get(entry.id, [])
            for v in variants:
                downloaded = v.downloaded or v.variant_id in available_names
                family_variants.append(
                    FamilyVariant(
                        model_id=v.variant_id,
                        parameter_count=v.parameter_count,
                        size_gb=round(v.size_gb, 1) if v.size_gb else None,
                        size_bytes=v.size_bytes,
                        quantization=v.quantization,
                        context_length=entry.context_length_default,
                        downloaded=downloaded,
                        license=entry.license,
                        embedding_dim=entry.embedding_dim,
                    )
                )

            # If no DB variants, create a synthetic one from the catalog entry
            if not variants:
                downloaded = entry.model_id in available_names or entry.model_id.split(":")[0] in available_names
                family_variants.append(
                    FamilyVariant(
                        model_id=entry.model_id,
                        parameter_count=entry.parameter_count,
                        context_length=entry.context_length_default,
                        downloaded=downloaded,
                        license=entry.license,
                        embedding_dim=entry.embedding_dim,
                    )
                )

        # Pick default variant: highest param_count, then smallest size_bytes
        if family_variants:
            family_variants.sort(key=lambda v: (-(v.parameter_count or 0), v.size_bytes or 0))
            default_variant = family_variants[0]
        else:
            default_variant = FamilyVariant(model_id="")

        # Compute context_range and param_range
        context_vals = [v.context_length for v in family_variants if v.context_length is not None]
        param_vals = [v.parameter_count for v in family_variants if v.parameter_count is not None]
        context_range = [min(context_vals), max(context_vals)] if context_vals else []
        param_range = [min(param_vals), max(param_vals)] if param_vals else []

        family_summaries.append(
            FamilySummary(
                family=family_name,
                display_name=entries[0].display_name,
                model_count=len(entries),
                capabilities=list(all_caps),
                default_variant=default_variant,
                context_range=context_range,
                param_range=param_range,
                license=entries[0].license,
                embedding_dim=entries[0].embedding_dim,
            )
        )

    # Separate embedding families
    embedding_families = [f for f in family_summaries if "embedding" in f.capabilities]
    text_families = [f for f in family_summaries if "embedding" not in f.capabilities]

    return ModelFamiliesResponse(
        families=text_families,
        embedding_families=embedding_families,
        total_families=len(family_summaries),
        total_models=len(catalog_entries),
    )


@router.get(
    "/models/families/{family}/variants",
    response_model=FamilyVariantsResponse,
    summary="Get all variants for a family",
)
async def get_family_variants(
    family: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Get all variants for a specific model family."""
    entries = db.execute(select(ModelCatalog).where(ModelCatalog.family == family)).scalars().all()

    if not entries:
        raise HTTPException(status_code=404, detail=f"Family '{family}' not found")

    catalog_ids = [e.id for e in entries]
    variants = db.execute(select(ModelVariant).where(ModelVariant.model_catalog_id.in_(catalog_ids))).scalars().all()

    catalog_by_id = {e.id: e for e in entries}

    # Get downloaded model names
    try:
        available = await llm_manager.list_all_models()
        available_names = {m.name for m in available}
    except Exception:
        available_names = set()

    family_variants: list[FamilyVariant] = []
    for v in variants:
        cat = catalog_by_id.get(v.model_catalog_id)
        downloaded = v.downloaded or v.variant_id in available_names
        family_variants.append(
            FamilyVariant(
                model_id=v.variant_id,
                parameter_count=v.parameter_count,
                size_gb=round(v.size_gb, 1) if v.size_gb else None,
                size_bytes=v.size_bytes,
                quantization=v.quantization,
                context_length=cat.context_length_default if cat else None,
                downloaded=downloaded,
                license=cat.license if cat else None,
                embedding_dim=cat.embedding_dim if cat else None,
            )
        )

    # Sort by param_count desc, size_bytes asc
    family_variants.sort(key=lambda v: (-(v.parameter_count or 0), v.size_bytes or 0))

    return FamilyVariantsResponse(
        family=family,
        display_name=entries[0].display_name,
        variants=family_variants,
    )


@router.get("/models/{model_id}", response_model=ModelDetailResponse)
async def get_model_detail(
    model_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Get detailed model info with variants."""
    # Try full tag first (qwen3:8b), then base name (qwen3)
    base = model_id.split(":")[0]
    model = db.execute(select(ModelCatalog).where(ModelCatalog.model_id == model_id)).scalar_one_or_none()
    if not model:
        model = db.execute(select(ModelCatalog).where(ModelCatalog.model_id == base)).scalar_one_or_none()

    # If not in DB, build from Ollama catalog data
    catalog_info: dict[str, Any] | None = None
    if not model:
        from backend.app.services.intelligence.ollama_catalog import get_ollama_catalog

        catalog_models, _ = await get_ollama_catalog()
        for cm in catalog_models:
            if cm.get("name") == model_id or cm.get("name") == base:
                catalog_info = cm
                break

    if not model and not catalog_info:
        raise HTTPException(status_code=404, detail=f"Model {model_id} not found")

    # Check if model is downloaded via Ollama
    available = await llm_manager.list_all_models()
    available_names = {m.name for m in available}
    resolved_id = model.model_id if model else model_id
    resolved_base = resolved_id.split(":")[0]
    downloaded = resolved_id in available_names or resolved_base in available_names

    # Build from catalog (Ollama JSON) when not in DB
    if catalog_info and not model:
        size_bytes = catalog_info.get("size", catalog_info.get("size_bytes", 0)) or 0
        param_size = catalog_info.get("parameter_size", "")
        # Prefer param count from model name over seed data
        param_count = _guess_param_count(resolved_id) or _guess_param_count(param_size or resolved_base) or 0
        if param_count >= 1:
            pc_str = f"{param_count:.1f}B" if param_count != int(param_count) else f"{int(param_count)}B"
        else:
            pc_str = f"{param_count * 1000:.0f}M"
        family = catalog_info.get("family", "")
        caps = catalog_info.get("capabilities", ["chat"])
        size_gb = size_bytes / (1024**3)
        desc = catalog_info.get("description", "")
        if not desc or desc.startswith("Ollama model:"):
            desc = f"{pc_str} parameter model ({size_gb:.1f} GB)"
            if family:
                desc += f" from {family} family"

        return {
            "model_id": resolved_id,
            "display_name": resolved_id.replace("-", " ").title(),
            "family": family,
            "parameter_count": param_count,
            "parameter_size": pc_str,
            "architecture": None,
            "context_length_default": catalog_info.get("context_length", 4096),
            "context_length_max": None,
            "capabilities": caps,
            "license": None,
            "recommended_use_cases": [],
            "description": desc,
            "tags": [],
            "benchmarks": None,
            "downloaded": downloaded,
            "variants": [],
        }

    # Path for models in DB
    assert model is not None
    variants = db.execute(select(ModelVariant).where(ModelVariant.model_catalog_id == model.id)).scalars().all()

    param_size = None
    if model.parameter_count:
        if model.parameter_count >= 1000:
            param_size = f"{model.parameter_count:.0f}B"
        elif model.parameter_count >= 1:
            param_size = f"{model.parameter_count:.1f}B"
        else:
            param_size = f"{model.parameter_count * 1000:.0f}M"

    return {
        "model_id": model.model_id,
        "display_name": model.display_name,
        "family": model.family,
        "parameter_count": model.parameter_count,
        "parameter_size": param_size,
        "architecture": model.architecture,
        "context_length_default": model.context_length_default,
        "context_length_max": model.context_length_max,
        "capabilities": model.capabilities or [],
        "license": model.license,
        "recommended_use_cases": model.recommended_use_cases or [],
        "description": model.description,
        "tags": model.tags or [],
        "benchmarks": model.benchmarks,
        "downloaded": downloaded,
        "variants": [
            {
                "variant_id": v.variant_id,
                "quantization": v.quantization,
                "quantization_level": v.quantization_level,
                "parameter_count": v.parameter_count,
                "size_bytes": v.size_bytes,
                "size_gb": round(v.size_gb, 1) if v.size_gb else None,
                "vram_required_gb": round(v.vram_required_gb, 1) if v.vram_required_gb else None,
                "quality_score": (v.quality_score / 100.0) if v.quality_score else None,
                "downloaded": v.downloaded,
                "ollama_tag": v.ollama_tag,
            }
            for v in variants
        ],
    }


@router.get("/models/{model_id}/inference-config", response_model=InferenceConfigResponse)
async def get_inference_config(
    model_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Get inference configuration for a model."""
    model = db.execute(select(ModelCatalog).where(ModelCatalog.model_id == model_id)).scalar_one_or_none()

    if not model:
        raise HTTPException(status_code=404, detail=f"Model {model_id} not found")

    config = {
        "model_id": model.model_id,
        "context_length": model.context_length_default,
        "temperature": 0.7,
        "top_p": 0.9,
        "top_k": 40,
        "repeat_penalty": 1.1,
        "seed": -1,
        "num_predict": 2048,
        "num_ctx": model.context_length_default,
    }

    if model.capabilities:
        if "vision" in model.capabilities:
            config["image_resolution"] = 1024
        if "code" in model.capabilities:
            config["temperature"] = 0.3
            config["top_p"] = 0.95

    return config


# ── Helper functions ────────────────────────────────────────────────


def _infer_model_type(model: dict) -> str:
    """Infer model_type from catalog entry capabilities."""
    caps = model.get("capabilities", [])
    if "code" in caps and "chat" not in caps:
        return "code"
    if "vision" in caps:
        return "vision"
    if "embedding" in caps:
        return "embedding"
    return "chat"


def _guess_param_count(name: str) -> float | None:
    """Extract parameter count from model name. Delegates to LLMManager helper."""
    raw = LLMManager._guess_parameter_count(name)
    if raw is None:
        return None
    raw = raw.strip().upper()
    try:
        if raw.endswith("B"):
            return float(raw[:-1])
        elif raw.endswith("M"):
            return float(raw[:-1]) / 1000.0
        else:
            return float(raw)
    except (ValueError, IndexError):
        return None


def _compute_type_counts(catalog: list[dict]) -> dict[str, int]:
    """Compute model type counts from catalog entries."""
    counts: dict[str, int] = {}
    for entry in catalog:
        model_type = entry.get("model_type", "chat")
        counts[model_type] = counts.get(model_type, 0) + 1
    return counts


def _compute_size_counts(catalog: list[dict]) -> dict[str, int]:
    """Compute model size category counts from catalog entries."""
    counts: dict[str, int] = {"small": 0, "medium": 0, "large": 0}
    for entry in catalog:
        param_val = entry.get("parameter_count")
        tags = entry.get("tags", []) or []
        if param_val is None:
            if "lightweight" in tags:
                counts["small"] += 1
            else:
                counts["medium"] += 1
        elif param_val <= 4.0:
            counts["small"] += 1
        elif param_val <= 14.0:
            counts["medium"] += 1
        else:
            counts["large"] += 1
    return counts


def _extract_variants(model_name: str, existing_catalog: list[dict]) -> list[str]:
    """Find sibling variants of a model already present in the catalog."""
    base = model_name.split(":")[0]
    variants: list[str] = []
    for entry in existing_catalog:
        if entry["name"].split(":")[0] == base:
            variants.append(entry["name"])
    if model_name not in variants:
        variants.append(model_name)
    return sorted(set(variants))


def _estimate_hardware(size_bytes: int) -> dict:
    """Rough RAM requirements based on model size in bytes."""
    if not size_bytes:
        return {"min_ram_gb": 4, "recommended_ram_gb": 8}
    ram_gb = size_bytes / (1024**3)
    # Add overhead for KV cache and framework
    min_ram = max(4, int(ram_gb * 1.2))
    rec_ram = max(8, int(ram_gb * 1.8))
    return {"min_ram_gb": min_ram, "recommended_ram_gb": rec_ram}


def _detect_hardware() -> dict:
    """Detect system hardware — delegates to hardware service."""
    profile = _detect_hardware_full()
    return profile.to_dict()


def _format_recommendations(recs: list) -> list[dict]:
    """Format recommendations for API response."""
    result = []
    for rec in recs:
        perf = rec.performance
        variant = rec.variant
        model = rec.catalog_entry
        result.append(
            {
                "model_id": model.model_id,
                "display_name": model.display_name,
                "family": model.family,
                "parameter_count": model.parameter_count,
                "capabilities": model.capabilities or [],
                "description": model.description,
                "score": round(rec.score, 1),
                "variant": {
                    "quantization": variant.quantization if variant else None,
                    "size_gb": round(variant.size_gb, 1) if variant else None,
                    "vram_required_gb": round(variant.vram_required_gb, 1) if variant else None,
                    "quality_score": (variant.quality_score / 100.0) if variant else None,
                }
                if variant
                else None,
                "performance": {
                    "tokens_per_second": round(perf.tokens_per_second, 1) if perf.tokens_per_second else None,
                    "prompt_eval_tps": round(perf.prompt_eval_tps, 1) if perf.prompt_eval_tps else None,
                    "memory_usage_gb": round(perf.memory_usage_gb, 1),
                    "vram_usage_gb": round(perf.vram_usage_gb, 1),
                    "quantization_quality": perf.quantization_quality,
                    "quality_notes": perf.quality_notes,
                    "speed_rating": perf.speed_rating,
                    "fit_rating": perf.fit_rating,
                    "context_length_max": perf.context_length_max,
                }
                if perf
                else None,
                "explanation": {
                    "why": rec.why_recommended,
                    "tradeoff": rec.quality_tradeoff,
                    "suitability": rec.hardware_suitability,
                },
            }
        )
    return result
