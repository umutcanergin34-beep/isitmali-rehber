#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Backlink Anchor Text Analiz Aracı
=================================

Backlink verilerini (URL + Anchor Text) okur, anchor text'leri 4 kategoriye
ayırır ve hedef oranlarla karşılaştırır:

    Tam Eşleşme (Exact)   -> hedef %20
    Yan Kelime  (LSI)     -> hedef %30
    Marka Adı   (Brand)   -> hedef %35
    Genel İfade (Generic) -> hedef %15

Sınıflandırma önceliği: Marka > Tam Eşleşme > LSI > Genel.
Boş anchor'lar (görsel linkler) ve çıplak URL anchor'ları "Genel" sayılır.

Kullanım:
    python backlink_analyzer.py --input backlinks.json \
        --brand "isitmali" --exact "ısıtmalı rehber" \
        --lsi "ısıtmalı yelek" "ısıtmalı eldiven" \
        [--tolerance 10] [--report rapor.json]

    python backlink_analyzer.py --demo        # örnek veriyle çalıştır

JSON formatı (iki biçim de desteklenir):
    [{"url": "https://site.com/a", "anchor": "ısıtmalı rehber"}, ...]
    {"backlinks": [ ... ]}
Anahtar adları: url | source_url | href  ve  anchor | anchor_text | text
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

# --------------------------------------------------------------------------
# Yapılandırma
# --------------------------------------------------------------------------

EXACT, LSI, BRAND, GENERIC = "exact", "lsi", "brand", "generic"

CATEGORY_LABELS = {
    EXACT: "Tam Eşleşme (Exact)",
    LSI: "Yan Kelime (LSI)",
    BRAND: "Marka Adı (Brand)",
    GENERIC: "Genel İfade (Generic)",
}

# Hedef oranlar (yüzde)
DEFAULT_TARGETS = {EXACT: 20.0, LSI: 30.0, BRAND: 35.0, GENERIC: 15.0}

# Hedeften kaç puan sapma alarm üretsin
DEFAULT_TOLERANCE = 10.0

# Genel ifade ipuçları (bilgi amaçlı; eşleşmeyen her şey zaten Genel sayılır)
URL_PATTERN = re.compile(r"^(https?://|www\.)|\.(com|net|org|info|io|co|tr)(/|$)", re.I)

DEMO_DATA = [
    {"url": "https://blog-a.com/yazi1", "anchor": "ısıtmalı rehber"},
    {"url": "https://blog-b.com/yazi2", "anchor": "ısıtmalı rehber"},
    {"url": "https://blog-c.com/yazi3", "anchor": "ısıtmalı rehber"},
    {"url": "https://blog-d.com/yazi4", "anchor": "en iyi ısıtmalı rehber"},
    {"url": "https://blog-e.com/yazi5", "anchor": "isitmali"},
    {"url": "https://blog-f.com/yazi6", "anchor": "İsıtmalı Rehber sitesi"},
    {"url": "https://blog-g.com/yazi7", "anchor": "ısıtmalı yelek"},
    {"url": "https://blog-h.com/yazi8", "anchor": "ısıtmalı eldiven önerileri"},
    {"url": "https://blog-i.com/yazi9", "anchor": "buraya tıklayın"},
    {"url": "https://blog-j.com/yazi10", "anchor": "https://isitmali.com"},
    {"url": "https://blog-k.com/yazi11", "anchor": ""},
    {"url": "https://blog-l.com/yazi12", "anchor": "devamını oku"},
]


# --------------------------------------------------------------------------
# Veri modelleri
# --------------------------------------------------------------------------

@dataclass
class Backlink:
    url: str
    anchor: str


@dataclass
class Config:
    brand_terms: list[str]
    exact_keywords: list[str]
    lsi_keywords: list[str]
    targets: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_TARGETS))
    tolerance: float = DEFAULT_TOLERANCE


class BacklinkDataError(Exception):
    """Veri okuma/doğrulama hataları için."""


# --------------------------------------------------------------------------
# Yardımcı fonksiyonlar
# --------------------------------------------------------------------------

def normalize(text: str) -> str:
    """Türkçe karakterleri koruyarak küçük harfe çevirir, boşlukları sadeleştirir.

    Python'un lower() fonksiyonu 'İ' harfini 'i̇' (noktalı birleşik) yapar;
    bunu önce elle düzeltiyoruz.
    """
    text = (text or "").replace("İ", "i").replace("I", "ı")
    text = text.lower()
    text = re.sub(r"[^\w\s]", " ", text, flags=re.UNICODE)  # noktalama temizle
    return re.sub(r"\s+", " ", text).strip()


def ascii_fold(text: str) -> str:
    """Türkçe karakterleri ASCII karşılığına çevirir (isitmali == ısıtmalı)."""
    table = str.maketrans("çğışöüÇĞİŞÖÜı", "cgisouCGISOUi")
    return text.translate(table)


def _key(text: str) -> str:
    return ascii_fold(normalize(text))


def _contains(haystack: str, needle: str) -> bool:
    """Kelime sınırına duyarlı içerme kontrolü ('isitmali' marka içinde de yakalanır)."""
    if not needle:
        return False
    return re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", haystack) is not None


# --------------------------------------------------------------------------
# Veri okuma
# --------------------------------------------------------------------------

def parse_backlinks(raw: Iterable) -> list[Backlink]:
    """Sözlük listesini veya (url, anchor) ikililerini Backlink listesine çevirir."""
    result: list[Backlink] = []
    for i, item in enumerate(raw):
        try:
            if isinstance(item, dict):
                url = next((item[k] for k in ("url", "source_url", "href") if k in item), "")
                anchor = next((item[k] for k in ("anchor", "anchor_text", "text") if k in item), "")
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                url, anchor = item[0], item[1]
            else:
                raise BacklinkDataError(f"Desteklenmeyen kayıt biçimi: {item!r}")
            result.append(Backlink(str(url or "").strip(), str(anchor or "").strip()))
        except BacklinkDataError as exc:
            print(f"⚠️  Kayıt #{i} atlandı: {exc}", file=sys.stderr)
    if not result:
        raise BacklinkDataError("Analiz edilecek geçerli backlink kaydı bulunamadı.")
    return result


def load_backlinks_from_json(path: str | Path) -> list[Backlink]:
    """JSON dosyasından backlink verilerini okur."""
    p = Path(path)
    if not p.is_file():
        raise BacklinkDataError(f"Dosya bulunamadı: {p}")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BacklinkDataError(f"Geçersiz JSON ({p}): {exc}") from exc
    except OSError as exc:
        raise BacklinkDataError(f"Dosya okunamadı ({p}): {exc}") from exc

    if isinstance(data, dict):
        data = data.get("backlinks")
    if not isinstance(data, list):
        raise BacklinkDataError("JSON bir liste veya {'backlinks': [...]} olmalı.")
    return parse_backlinks(data)


# --------------------------------------------------------------------------
# Sınıflandırma
# --------------------------------------------------------------------------

def classify_anchor(anchor: str, cfg: Config) -> str:
    """Tek bir anchor'ı kategorize eder (öncelik: Marka > Exact > LSI > Genel)."""
    a = _key(anchor)
    if not a or URL_PATTERN.search(anchor.strip().lower()):
        # Boş (görsel) veya çıplak URL; marka domaini içeriyorsa marka say
        brand_hit = any(_contains(_key(anchor), _key(b)) for b in cfg.brand_terms)
        return BRAND if brand_hit else GENERIC

    # Marka kontrolü, anahtar kelime ifadeleri çıkarıldıktan sonra yapılır; böylece
    # marka adı anahtar kelimenin parçasıysa ("ısıtmalı rehber" içindeki "ısıtmalı")
    # tam eşleşme yanlışlıkla marka sayılmaz.
    stripped = a
    for kw in sorted(cfg.exact_keywords + cfg.lsi_keywords, key=len, reverse=True):
        k = _key(kw)
        if k:
            stripped = re.sub(rf"(?<!\w){re.escape(k)}(?!\w)", " ", stripped)
    if any(_contains(stripped, _key(b)) for b in cfg.brand_terms):
        return BRAND
    if any(a == _key(k) for k in cfg.exact_keywords):
        return EXACT
    # Anchor içinde exact keyword geçiyorsa (örn. "en iyi ısıtmalı rehber") kısmi eşleşme:
    # tam eşleşme riski taşıdığı için Exact sayılır.
    if any(_contains(a, _key(k)) for k in cfg.exact_keywords):
        return EXACT
    if any(_contains(a, _key(k)) for k in cfg.lsi_keywords):
        return LSI
    return GENERIC


def analyze(backlinks: list[Backlink], cfg: Config) -> dict:
    """Tüm backlink'leri sınıflandırır, sayım ve oranları döndürür."""
    counts: Counter = Counter()
    examples: dict[str, list[str]] = {c: [] for c in CATEGORY_LABELS}
    for bl in backlinks:
        cat = classify_anchor(bl.anchor, cfg)
        counts[cat] += 1
        label = bl.anchor or "(boş / görsel link)"
        if label not in examples[cat] and len(examples[cat]) < 3:
            examples[cat].append(label)

    total = len(backlinks)
    rows = []
    alerts = []
    for cat, label in CATEGORY_LABELS.items():
        count = counts.get(cat, 0)
        pct = count / total * 100
        target = cfg.targets[cat]
        diff = pct - target
        rows.append({
            "category": cat, "label": label, "count": count,
            "percent": round(pct, 2), "target": target,
            "diff": round(diff, 2), "examples": examples[cat],
        })
        if abs(diff) > cfg.tolerance:
            alerts.append(_build_alert(cat, label, pct, target, diff))

    return {"total": total, "tolerance": cfg.tolerance, "rows": rows, "alerts": alerts}


def _build_alert(cat: str, label: str, pct: float, target: float, diff: float) -> str:
    if cat == EXACT and diff > 0:
        return (f"⚠️ Aşırı optimizasyon riski! Tam eşleşme oranı %{pct:.1f} "
                f"(hedef %{target:.0f}, +{diff:.1f} puan). Anchor çeşitliliğini artırın.")
    if diff > 0:
        return f"⚠️ {label} oranı hedefin üstünde: %{pct:.1f} (hedef %{target:.0f}, +{diff:.1f} puan)."
    return f"⚠️ {label} oranı hedefin altında: %{pct:.1f} (hedef %{target:.0f}, {diff:.1f} puan)."


# --------------------------------------------------------------------------
# Raporlama
# --------------------------------------------------------------------------

def print_report(result: dict) -> None:
    """Sonuçları konsola tablo olarak yazdırır."""
    line = "=" * 86
    print(f"\n{line}\n BACKLINK ANCHOR TEXT ANALİZİ  |  Toplam backlink: {result['total']}\n{line}")
    print(f"{'Kategori':<26}{'Adet':>6}{'Mevcut %':>11}{'Hedef %':>10}{'Fark':>9}  Durum")
    print("-" * 86)
    for r in result["rows"]:
        ok = abs(r["diff"]) <= result["tolerance"]
        status = "✅ Uygun" if ok else "⚠️ Sapma"
        print(f"{r['label']:<26}{r['count']:>6}{r['percent']:>10.1f}%{r['target']:>9.0f}%"
              f"{r['diff']:>+8.1f}  {status}")
    print("-" * 86)
    print(f"(Tolerans: ±{result['tolerance']:.0f} puan)\n")

    print("Örnek anchor'lar:")
    for r in result["rows"]:
        print(f"  • {r['label']}: {', '.join(r['examples']) or '-'}")

    print("\nUYARILAR:")
    if result["alerts"]:
        for a in result["alerts"]:
            print(f"  {a}")
    else:
        print("  ✅ Anchor dağılımı hedef oranlarla uyumlu.")
    print(line)


def save_report(result: dict, path: str | Path) -> None:
    """Sonucu JSON dosyasına kaydeder."""
    try:
        Path(path).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n📄 Rapor kaydedildi: {path}")
    except OSError as exc:
        print(f"❌ Rapor kaydedilemedi: {exc}", file=sys.stderr)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Backlink anchor text dağılım analizi")
    p.add_argument("--input", "-i", help="Backlink JSON dosyası")
    p.add_argument("--demo", action="store_true", help="Örnek veriyle çalıştır")
    p.add_argument("--brand", nargs="+", default=["isitmali"], help="Marka terimleri")
    p.add_argument("--exact", nargs="+", default=["ısıtmalı rehber"], help="Tam eşleşme anahtar kelimeleri")
    p.add_argument("--lsi", nargs="*", default=["ısıtmalı yelek", "ısıtmalı eldiven"],
                   help="Yan (LSI) kelimeler")
    p.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE,
                   help="Hedeften izin verilen sapma (puan), varsayılan 10")
    p.add_argument("--report", help="Sonucu JSON olarak kaydet")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.demo:
            backlinks = parse_backlinks(DEMO_DATA)
        elif args.input:
            backlinks = load_backlinks_from_json(args.input)
        else:
            print("❌ --input <dosya.json> veya --demo belirtin.", file=sys.stderr)
            return 2

        cfg = Config(args.brand, args.exact, args.lsi or [], tolerance=args.tolerance)
        result = analyze(backlinks, cfg)
        print_report(result)
        if args.report:
            save_report(result, args.report)
        return 0
    except BacklinkDataError as exc:
        print(f"❌ Veri hatası: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # beklenmeyen hatalar
        print(f"❌ Beklenmeyen hata: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
