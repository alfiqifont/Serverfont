
from fontTools.ttLib import TTFont
from io import BytesIO
import re
from fontTools.pens.recordingPen import RecordingPen
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
try:
    from fontTools.pens.t2CharStringPen import T2CharStringPen
    HAS_T2_PEN = True
except ImportError:
    HAS_T2_PEN = False

HAS_INSTANCER = False
_instancer_func = None
_mutator_func = None

try:
    from fontTools.instancer import instantiateVariableFont as _inst
    _instancer_func = _inst
    HAS_INSTANCER = True
except ImportError:
    pass

if not HAS_INSTANCER:
    try:
        from fontTools.varLib.instancer import instantiateVariableFont as _inst2
        _instancer_func = _inst2
        HAS_INSTANCER = True
    except ImportError:
        pass

HAS_MUTATOR = False
if not HAS_INSTANCER:
    try:
        from fontTools.varLib.mutator import instantiateVariableFont as _mut
        _mutator_func = _mut
        HAS_MUTATOR = True
    except ImportError:
        pass

def _save_os2_metrics(font):
    """Save OS/2 and head metrics before instancing to prevent size changes."""
    saved = {}
    if 'OS/2' in font:
        os2 = font['OS/2']
        saved['os2'] = {
            'sTypoAscender': os2.sTypoAscender,
            'sTypoDescender': os2.sTypoDescender,
            'sTypoLineGap': os2.sTypoLineGap,
            'usWinAscent': os2.usWinAscent,
            'usWinDescent': os2.usWinDescent,
            'sxHeight': getattr(os2, 'sxHeight', None),
            'sCapHeight': getattr(os2, 'sCapHeight', None),
        }
    if 'hhea' in font:
        hhea = font['hhea']
        saved['hhea'] = {
            'ascent': hhea.ascent,
            'descent': hhea.descent,
            'lineGap': hhea.lineGap,
        }
    if 'head' in font:
        saved['head'] = {
            'unitsPerEm': font['head'].unitsPerEm,
        }
    return saved

def _restore_os2_metrics(font, saved):
    """Restore OS/2 and hhea metrics after instancing to keep original size."""
    if 'os2' in saved and 'OS/2' in font:
        os2 = font['OS/2']
        m = saved['os2']
        os2.sTypoAscender = m['sTypoAscender']
        os2.sTypoDescender = m['sTypoDescender']
        os2.sTypoLineGap = m['sTypoLineGap']
        os2.usWinAscent = m['usWinAscent']
        os2.usWinDescent = m['usWinDescent']
        if m['sxHeight'] is not None and hasattr(os2, 'sxHeight'):
            os2.sxHeight = m['sxHeight']
        if m['sCapHeight'] is not None and hasattr(os2, 'sCapHeight'):
            os2.sCapHeight = m['sCapHeight']
    if 'hhea' in saved and 'hhea' in font:
        hhea = font['hhea']
        m = saved['hhea']
        hhea.ascent = m['ascent']
        hhea.descent = m['descent']
        hhea.lineGap = m['lineGap']

def _freeze_variable_font(font, axis_values):
    # Save metrics BEFORE instancing to prevent size distortion
    saved_metrics = _save_os2_metrics(font)

    if HAS_INSTANCER:
        try:
            _instancer_func(font, axis_values, inplace=True)
            _restore_os2_metrics(font, saved_metrics)
            return True, None
        except TypeError:
            pass
        try:
            result = _instancer_func(font, axis_values)
            for tag in result.keys():
                font[tag] = result[tag]
            _restore_os2_metrics(font, saved_metrics)
            return True, None
        except Exception as e:
            return False, str(e)
    
    if HAS_MUTATOR:
        try:
            instance = _mutator_func(font, axis_values)
            _restore_os2_metrics(instance, saved_metrics)
            out = BytesIO()
            instance.save(out)
            return True, out.getvalue()
        except Exception as e:
            return False, str(e)
    
    if 'fvar' not in font:
        return False, "No fvar table"
    
    fvar = font['fvar']
    for axis in fvar.axes:
        if axis.axisTag in axis_values:
            val = axis_values[axis.axisTag]
            axis.defaultValue = val
            axis.minValue = val
            axis.maxValue = val
    
    remaining = [a for a in fvar.axes if a.axisTag not in axis_values]
    if len(remaining) == 0:
        for tag in ['fvar', 'gvar', 'cvar', 'avar', 'STAT', 'MVAR', 'HVAR', 'VVAR']:
            if tag in font:
                del font[tag]
    _restore_os2_metrics(font, saved_metrics)
    return True, None

def get_features_py(font_bytes):
    font = TTFont(BytesIO(font_bytes))
    
    mandatory_shaping = {'rlig','rclt','calt','liga','kern','mark','mkmk','dist','curs','ccmp'}

    def get_table_features(table_tag):
        if table_tag not in font: return {}
        table = font[table_tag].table
        if not hasattr(table, 'FeatureList') or not table.FeatureList: return {}
        feats = {}
        for record in table.FeatureList.FeatureRecord:
            tag = record.FeatureTag
            if tag not in feats:
                feats[tag] = set()
            feats[tag].update(record.Feature.LookupListIndex)
        return feats

    gsub_feats = get_table_features('GSUB')
    gpos_feats = get_table_features('GPOS')

    available = set(gsub_feats.keys()).union(gpos_feats.keys())
    available_optional = sorted([tag for tag in available if tag not in mandatory_shaping])

    
    gsub_mandatory = ['rlig','rclt','calt','liga']
    gpos_mandatory = ['kern','dist','mark','mkmk','curs']
    
    frozen_features = []
    
    for tag in available_optional:
        gsub_lookups = gsub_feats.get(tag, set())
        is_frozen_gsub = True
        if gsub_lookups:
            found_in_any = False
            for m_tag in gsub_mandatory:
                if m_tag in gsub_feats and gsub_lookups.issubset(gsub_feats[m_tag]):
                    found_in_any = True
                    break
            if not found_in_any:
                is_frozen_gsub = False
                
        gpos_lookups = gpos_feats.get(tag, set())
        is_frozen_gpos = True
        if gpos_lookups:
            found_in_any = False
            for m_tag in gpos_mandatory:
                if m_tag in gpos_feats and gpos_lookups.issubset(gpos_feats[m_tag]):
                    found_in_any = True
                    break
            if not found_in_any:
                is_frozen_gpos = False
                
        if is_frozen_gsub and is_frozen_gpos and (gsub_lookups or gpos_lookups):
            frozen_features.append(tag)

    return {"available": available_optional, "frozen": frozen_features}

def get_variable_info_py(font_bytes):
    font = TTFont(BytesIO(font_bytes))
    was_variable = False
    if 'fvar' not in font:
        if 'name' in font:
            name_table = font['name']
            for record in name_table.names:
                if record.nameID in (1, 3, 4, 6):
                    try:
                        name_str = record.toUnicode().lower()
                        if any(k in name_str for k in ['variable', 'vf', '-instance', 'mob']):
                            was_variable = True
                            break
                    except:
                        pass
        if any(tag in font for tag in ['STAT', 'HVAR', 'VVAR', 'MVAR', 'avar']):
            was_variable = True
        return {"isVariable": False, "axes": [], "wasVariable": was_variable}
    fvar = font['fvar']
    name_table = font.get('name')
    axes = []
    pinned_axes = []
    for axis in fvar.axes:
        axis_name = axis.axisTag
        if name_table:
            name_record = name_table.getName(axis.axisNameID, 3, 1, 0x0409)
            if name_record:
                axis_name = name_record.toUnicode()
            else:
                name_record = name_table.getName(axis.axisNameID, 1, 0, 0)
                if name_record:
                    axis_name = name_record.toUnicode()
        if axis.minValue == axis.maxValue:
            pinned_axes.append({"tag": axis.axisTag, "name": axis_name, "value": axis.defaultValue})
        else:
            axes.append({
                "tag": axis.axisTag,
                "name": axis_name,
                "minValue": axis.minValue,
                "defaultValue": axis.defaultValue,
                "maxValue": axis.maxValue,
            })
    return {"isVariable": True, "axes": axes, "pinnedAxes": pinned_axes, "wasVariable": False}

def analyze_font_py(font_bytes):
    """Single-pass analyzer: opens TTFont once and returns both feature info
    and variable-font info. Halves the parse cost vs. calling the two
    separate functions."""
    font = TTFont(BytesIO(font_bytes))

    # ---- features (mirrors get_features_py without reopening the font) ----
    mandatory_shaping = {'rlig','rclt','calt','liga','kern','mark','mkmk','dist','curs','ccmp'}
    def _tbl_feats(tag):
        if tag not in font: return {}
        t = font[tag].table
        if not hasattr(t, 'FeatureList') or not t.FeatureList: return {}
        d = {}
        for rec in t.FeatureList.FeatureRecord:
            d.setdefault(rec.FeatureTag, set()).update(rec.Feature.LookupListIndex)
        return d
    gsub_feats = _tbl_feats('GSUB')
    gpos_feats = _tbl_feats('GPOS')
    available_optional = sorted([t for t in set(gsub_feats)|set(gpos_feats) if t not in mandatory_shaping])
    gsub_mandatory = ['rlig','rclt','calt','liga']
    gpos_mandatory = ['kern','dist','mark','mkmk','curs']
    frozen_features = []
    for tag in available_optional:
        gs = gsub_feats.get(tag, set())
        fg = True
        if gs:
            fg = False
            for m in gsub_mandatory:
                if m in gsub_feats and gs.issubset(gsub_feats[m]):
                    fg = True; break
        gp = gpos_feats.get(tag, set())
        fp = True
        if gp:
            fp = False
            for m in gpos_mandatory:
                if m in gpos_feats and gp.issubset(gpos_feats[m]):
                    fp = True; break
        if fg and fp and (gs or gp):
            frozen_features.append(tag)

    # ---- variable info ----
    was_variable = False
    axes = []
    pinned_axes = []
    is_variable = 'fvar' in font
    if is_variable:
        fvar = font['fvar']
        name_table = font.get('name')
        for axis in fvar.axes:
            axis_name = axis.axisTag
            if name_table:
                nr = name_table.getName(axis.axisNameID, 3, 1, 0x0409)
                if nr: axis_name = nr.toUnicode()
                else:
                    nr = name_table.getName(axis.axisNameID, 1, 0, 0)
                    if nr: axis_name = nr.toUnicode()
            if axis.minValue == axis.maxValue:
                pinned_axes.append({"tag": axis.axisTag, "name": axis_name, "value": axis.defaultValue})
            else:
                axes.append({"tag": axis.axisTag, "name": axis_name,
                             "minValue": axis.minValue, "defaultValue": axis.defaultValue,
                             "maxValue": axis.maxValue})
    else:
        if 'name' in font:
            for rec in font['name'].names:
                if rec.nameID in (1, 3, 4, 6):
                    try:
                        s = rec.toUnicode().lower()
                        if any(k in s for k in ['variable', 'vf', '-instance', 'mob']):
                            was_variable = True; break
                    except: pass
        if any(t in font for t in ['STAT', 'HVAR', 'VVAR', 'MVAR', 'avar']):
            was_variable = True

    return {
        "features": {"available": available_optional, "frozen": frozen_features},
        "variable": {"isVariable": is_variable, "axes": axes,
                     "pinnedAxes": pinned_axes, "wasVariable": was_variable},
    }


STANDARD_AXIS_RANGES = {
    'wght': (1, 1000),
    'wdth': (25, 200),
    'ital': (0, 1),
    'slnt': (-90, 90),
    'opsz': (5, 1200),
    'GRAD': (-1000, 1000),
    'CASL': (0, 1),
    'CRSV': (0, 1),
    'FILL': (0, 1),
    'MONO': (0, 1),
    'SOFT': (0, 100),
    'WONK': (0, 1),
}

def unfreeze_axes_py(font_bytes):
    font = TTFont(BytesIO(font_bytes))
    if 'fvar' not in font:
        return {"success": False, "error": "No fvar table"}
    
    fvar = font['fvar']
    has_gvar = 'gvar' in font
    has_cvar = 'cvar' in font
    has_variation_data = has_gvar or has_cvar
    
    restored = []
    for axis in fvar.axes:
        if axis.minValue == axis.maxValue:
            tag = axis.axisTag
            current_val = axis.defaultValue
            if tag in STANDARD_AXIS_RANGES:
                mn, mx = STANDARD_AXIS_RANGES[tag]
                mn = min(mn, current_val)
                mx = max(mx, current_val)
            else:
                if current_val == 0:
                    mn, mx = -100, 100
                else:
                    mn = current_val * 0.25
                    mx = current_val * 2.0
                    if mn > mx:
                        mn, mx = mx, mn
            axis.minValue = mn
            axis.maxValue = mx
            restored.append({"tag": tag, "value": current_val, "newMin": mn, "newMax": mx})
    
    if not restored:
        return {"success": False, "error": "No pinned axes found"}
    
    saved_metrics = _save_os2_metrics(font)
    _restore_os2_metrics(font, saved_metrics)
    
    out = BytesIO()
    font.save(out)
    return {
        "success": True,
        "bytes": out.getvalue(),
        "restored": [r["tag"] for r in restored],
        "details": restored,
        "has_variation_data": has_variation_data,
    }

def freeze_features_on_font(font, font_bytes_for_analysis, features_to_freeze_set):
    info = get_features_py(font_bytes_for_analysis)
    currently_frozen = set(info['frozen'])
    features_to_unfreeze = currently_frozen - features_to_freeze_set
    features_to_add = features_to_freeze_set - currently_frozen
    
    if features_to_add and features_to_unfreeze:
        action = 'mixed'
    elif features_to_unfreeze:
        action = 'unfreeze'
    else:
        action = 'freeze'
    
    def process_table(table_tag, mandatory_tags, preferred_tag=None, safe_tags=None, fallback_tag=None):
        if table_tag not in font: return 0, []
        table = font[table_tag].table
        if not hasattr(table, 'FeatureList') or not table.FeatureList: return 0, []
        
        lookups_to_remove = set()
        for record in table.FeatureList.FeatureRecord:
            if record.FeatureTag in features_to_unfreeze:
                lookups_to_remove.update(record.Feature.LookupListIndex)
                
        lookups_to_add = []
        lookups_to_add_seen = set()
        for record in table.FeatureList.FeatureRecord:
            if record.FeatureTag in features_to_add:
                for l in record.Feature.LookupListIndex:
                    if l not in lookups_to_add_seen:
                        lookups_to_add.append(l)
                        lookups_to_add_seen.add(l)
                
        changes = 0
        injected = set()
        
        available_mandatory = set()
        for record in table.FeatureList.FeatureRecord:
            if record.FeatureTag in mandatory_tags:
                available_mandatory.add(record.FeatureTag)
        
        if safe_tags:
            safe_available = [t for t in safe_tags if t in available_mandatory]
            if safe_available:
                inject_targets = {safe_available[0]}
            elif preferred_tag and preferred_tag in available_mandatory:
                inject_targets = {preferred_tag}
            else:
                inject_targets = set()
        elif preferred_tag and preferred_tag in available_mandatory:
            inject_targets = {preferred_tag}
        else:
            inject_targets = available_mandatory
        
        new_tag = preferred_tag or fallback_tag
        if lookups_to_add and not inject_targets and new_tag:
            # Resolve these classes where they are used instead of relying on
            # module globals that can be absent in an already-running worker.
            from fontTools.ttLib.tables import otTables
            new_record = otTables.FeatureRecord()
            new_record.FeatureTag = new_tag
            new_record.Feature = otTables.Feature()
            new_record.Feature.FeatureParams = None
            new_record.Feature.LookupListIndex = list(lookups_to_add)
            new_record.Feature.LookupCount = len(lookups_to_add)
            new_feat_idx = len(table.FeatureList.FeatureRecord)
            table.FeatureList.FeatureRecord.append(new_record)
            table.FeatureList.FeatureCount = len(table.FeatureList.FeatureRecord)
            if hasattr(table, 'ScriptList') and table.ScriptList:
                for script_record in table.ScriptList.ScriptRecord:
                    script = script_record.Script
                    def _add_feat_idx(ls):
                        if ls is None:
                            return
                        if new_feat_idx not in ls.FeatureIndex:
                            ls.FeatureIndex.append(new_feat_idx)
                            ls.FeatureCount = len(ls.FeatureIndex)
                    _add_feat_idx(script.DefaultLangSys)
                    if script.LangSysRecord:
                        for lang_record in script.LangSysRecord:
                            _add_feat_idx(lang_record.LangSys)
            changes = len(lookups_to_add)
            injected.add(new_tag)
            return changes, list(injected)
        
        for record in table.FeatureList.FeatureRecord:
            if record.FeatureTag in mandatory_tags:
                orig_lookups = [l for l in record.Feature.LookupListIndex if l not in lookups_to_remove]
                if record.FeatureTag in inject_targets:
                    for l in lookups_to_add:
                        if l not in orig_lookups:
                            orig_lookups.append(l)
                if orig_lookups != list(record.Feature.LookupListIndex):
                    record.Feature.LookupListIndex[:] = orig_lookups
                    changes += len(lookups_to_add) + len(lookups_to_remove)
                    injected.add(record.FeatureTag)
        return changes, list(injected)

    gsub_changes, gsub_injected = process_table('GSUB', ['rlig','rclt','calt','liga'],
        preferred_tag='calt', safe_tags=['calt','liga'])
    gpos_changes, gpos_injected = process_table('GPOS', ['kern','dist','mark','mkmk','curs'], fallback_tag='kern')
    
    return {
        "gsub_changes": gsub_changes,
        "gpos_changes": gpos_changes,
        "gsub_injected": gsub_injected,
        "gpos_injected": gpos_injected,
        "action": action,
        "features_to_add": features_to_add,
        "features_to_unfreeze": features_to_unfreeze,
    }

def _update_font_names(font, has_frozen_features):
    name_changes = []
    if 'name' not in font:
        return name_changes
    name_table = font['name']
    for record in name_table.names:
        if record.nameID in (1, 3, 4, 6, 16):
            try:
                old_name = record.toUnicode()
                new_name = old_name
                if has_frozen_features:
                    if " mob" not in old_name.lower() and "-mob" not in old_name.lower():
                        suffix = "-mob" if record.nameID == 6 else " mob"
                        new_name = old_name + suffix
                else:
                    new_name = re.sub(r'[\s\-]?[Mm][Oo][Bb]$', '', old_name)
                    new_name = re.sub(r'[\s\-]?[Mm][Oo][Bb]([\s\-])', r'\1', new_name)
                if new_name != old_name:
                    if record.platformID == 3:
                        record.string = new_name.encode('utf_16_be')
                    elif record.platformID == 1:
                        record.string = new_name.encode('mac_roman', errors='ignore')
                    else:
                        record.string = new_name.encode('utf-8', errors='ignore')
                    name_changes.append(f"ID {record.nameID}")
            except Exception:
                pass
    return name_changes

def _remove_unselected_features(font, features_to_keep_set, all_optional_set):
    shaping_tags = {'init','medi','fina','isol','ccmp','rlig','rclt','calt','liga',
                    'kern','dist','mark','mkmk','curs','locl','blwf','blws','half',
                    'haln','nukt','akhn','rphf','rkrf','pref','pstf','psts','abvs',
                    'blwf','cjct','vatu','cfar','stch'}
    features_to_remove = (all_optional_set - features_to_keep_set) - shaping_tags
    if not features_to_remove:
        return 0, []

    removed_count = 0
    removed_tags = []

    for table_tag in ('GSUB', 'GPOS'):
        if table_tag not in font:
            continue
        table = font[table_tag].table
        if not hasattr(table, 'FeatureList') or not table.FeatureList:
            continue

        lookups_in_removed = set()
        lookups_in_kept = set()
        indices_to_remove = set()

        for i, record in enumerate(table.FeatureList.FeatureRecord):
            if record.FeatureTag in features_to_remove:
                lookups_in_removed.update(record.Feature.LookupListIndex)
                indices_to_remove.add(i)
                if record.FeatureTag not in removed_tags:
                    removed_tags.append(record.FeatureTag)
                removed_count += 1
            else:
                lookups_in_kept.update(record.Feature.LookupListIndex)

        if not indices_to_remove:
            continue

        exclusive_lookups = lookups_in_removed - lookups_in_kept

        if exclusive_lookups and hasattr(table, 'LookupList') and table.LookupList:
            for idx in exclusive_lookups:
                if idx < len(table.LookupList.Lookup):
                    lookup = table.LookupList.Lookup[idx]
                    lookup.SubTable = []
                    lookup.SubTableCount = 0

        mandatory_shaping = {'rlig', 'rclt', 'calt', 'liga', 'kern', 'dist', 'mark', 'mkmk', 'curs'}
        for record in table.FeatureList.FeatureRecord:
            if record.FeatureTag in mandatory_shaping and record.FeatureTag not in indices_to_remove:
                cleaned = [l for l in record.Feature.LookupListIndex if l not in exclusive_lookups]
                if len(cleaned) != len(record.Feature.LookupListIndex):
                    record.Feature.LookupListIndex[:] = cleaned

        old_to_new = {}
        new_idx = 0
        for i in range(len(table.FeatureList.FeatureRecord)):
            if i not in indices_to_remove:
                old_to_new[i] = new_idx
                new_idx += 1

        table.FeatureList.FeatureRecord = [r for i, r in enumerate(table.FeatureList.FeatureRecord) if i not in indices_to_remove]
        table.FeatureList.FeatureCount = len(table.FeatureList.FeatureRecord)

        if hasattr(table, 'ScriptList') and table.ScriptList:
            for script_record in table.ScriptList.ScriptRecord:
                script = script_record.Script
                def _remap_langsys(ls):
                    if ls is None:
                        return
                    ls.FeatureIndex = [old_to_new[fi] for fi in ls.FeatureIndex if fi in old_to_new]
                    ls.FeatureCount = len(ls.FeatureIndex)
                    if hasattr(ls, 'ReqFeatureIndex') and ls.ReqFeatureIndex is not None and ls.ReqFeatureIndex != 0xFFFF:
                        if ls.ReqFeatureIndex in old_to_new:
                            ls.ReqFeatureIndex = old_to_new[ls.ReqFeatureIndex]
                        else:
                            ls.ReqFeatureIndex = 0xFFFF
                _remap_langsys(script.DefaultLangSys)
                if script.LangSysRecord:
                    for lang_record in script.LangSysRecord:
                        _remap_langsys(lang_record.LangSys)

    return removed_count, removed_tags

def freeze_features_py(font_bytes, features_to_freeze):
    font = TTFont(BytesIO(font_bytes))
    features_to_freeze = set(features_to_freeze)
    res = freeze_features_on_font(font, font_bytes, features_to_freeze)
    gsub_changes = res["gsub_changes"]
    gpos_changes = res["gpos_changes"]
    action = res["action"]
    
    if gsub_changes == 0 and gpos_changes == 0 and (res["features_to_add"] or res["features_to_unfreeze"]):
        return {"success": False, "error": "No target mandatory features found in font to apply modifications"}
        
    name_changes = _update_font_names(font, len(features_to_freeze) > 0)
    out = BytesIO()
    font.save(out)
    return {
        "success": True,
        "lookups_count": gsub_changes + gpos_changes,
        "injected_into": res["gsub_injected"] + res["gpos_injected"],
        "source_features": list(features_to_freeze),
        "name_changes": name_changes,
        "action": action,
        "bytes": out.getvalue()
    }

def _rename_font(font, new_name):
    """Rename the font fully so it registers as a unique family in OS font books
    (e.g. Fontoo on iOS, Adobe Creative Cloud)."""
    if not new_name:
        return []
    new_name = new_name.strip()
    if not new_name:
        return []

    ps_name = re.sub(r'[\s()\[\]{}<>/%]+', '-', new_name)
    ps_name = re.sub(r'-+', '-', ps_name).strip('-')[:63] or "Font"

    changes = []
    if 'name' in font:
        name_table = font['name']
        targets = {
            1: new_name, 2: 'Regular', 3: new_name, 4: new_name, 6: ps_name,
            16: new_name, 17: 'Regular', 18: new_name,
            21: new_name, 22: 'Regular', 25: ps_name,
        }
        for record in list(name_table.names):
            try:
                old = record.toUnicode()
                cleaned = re.sub(r'\s*[-_]?\s*Instance\b', '', old, flags=re.IGNORECASE).strip()
                if cleaned != old and record.nameID not in targets:
                    if record.platformID == 3:
                        record.string = cleaned.encode('utf_16_be')
                    elif record.platformID == 1:
                        record.string = cleaned.encode('mac_roman', errors='ignore')
                    else:
                        record.string = cleaned.encode('utf-8', errors='ignore')
            except Exception:
                pass
        for record in name_table.names:
            if record.nameID not in targets:
                continue
            value = targets[record.nameID]
            try:
                if record.platformID == 3:
                    record.string = value.encode('utf_16_be')
                elif record.platformID == 1:
                    record.string = value.encode('mac_roman', errors='ignore')
                else:
                    record.string = value.encode('utf-8', errors='ignore')
                changes.append(f"ID {record.nameID}")
            except Exception:
                pass

    if 'CFF ' in font:
        try:
            cff = font['CFF '].cff
            if hasattr(cff, 'fontNames') and cff.fontNames:
                cff.fontNames = [ps_name]
                changes.append("CFF.fontNames")
            if hasattr(cff, 'topDictIndex'):
                top_dict = cff.topDictIndex[0]
                if hasattr(top_dict, 'FullName'):
                    top_dict.FullName = new_name
                    changes.append("CFF.FullName")
                if hasattr(top_dict, 'FamilyName'):
                    top_dict.FamilyName = new_name
                    changes.append("CFF.FamilyName")
        except Exception:
            pass
    return changes

def freeze_all_py(font_bytes, axis_values=None, features_to_freeze=None, all_optional=None, custom_name=None):
    font = TTFont(BytesIO(font_bytes))
    axis_method = None
    metrics_preserved = False
    if axis_values and len(axis_values) > 0 and 'fvar' in font:
        metrics_preserved = True
        success, extra = _freeze_variable_font(font, dict(axis_values))
        if not success:
            return {"success": False, "error": f"Axis freeze failed: {extra}"}
        if isinstance(extra, bytes):
            font = TTFont(BytesIO(extra))
        axis_method = "instancer" if HAS_INSTANCER else ("mutator" if HAS_MUTATOR else "manual")
    
    feat_result = None
    has_frozen = False
    if features_to_freeze is not None:
        tmp = BytesIO()
        font.save(tmp)
        current_bytes = tmp.getvalue()
        font = TTFont(BytesIO(current_bytes))
        feat_set = set(features_to_freeze)
        feat_result = freeze_features_on_font(font, current_bytes, feat_set)
        has_frozen = len(feat_set) > 0
        _update_font_names(font, has_frozen)

    rename_changes = []
    if custom_name:
        rename_changes = _rename_font(font, custom_name)
    
    out = BytesIO()
    font.save(out)
    
    result = {"success": True, "bytes": out.getvalue(), "metrics_preserved": metrics_preserved}
    if axis_values:
        result["frozen_axes"] = list(axis_values.keys())
        result["axis_method"] = axis_method
    if feat_result:
        result["lookups_count"] = feat_result["gsub_changes"] + feat_result["gpos_changes"]
        result["injected_into"] = feat_result["gsub_injected"] + feat_result["gpos_injected"]
        result["action"] = feat_result["action"]
    if features_to_freeze:
        result["source_features"] = list(features_to_freeze)
    result["has_frozen"] = has_frozen
    result["rename_changes"] = rename_changes
    return result

def list_glyphs_py(font_bytes, max_count=4000):
    font = TTFont(BytesIO(font_bytes))
    cmap = font.getBestCmap() or {}
    rev_cmap = {}
    for cp, name in cmap.items():
        if name not in rev_cmap:
            rev_cmap[name] = cp
    glyph_set = font.getGlyphSet()
    has_glyf = 'glyf' in font
    has_cff = 'CFF ' in font or 'CFF2' in font
    upem = font['head'].unitsPerEm if 'head' in font else 1000
    order = font.getGlyphOrder() or []
    glyphs = []
    for name in order[:max_count]:
        try:
            g = glyph_set[name]
            sp = SVGPathPen(glyph_set)
            g.draw(sp)
            path = sp.getCommands()
            if not path:
                continue
            bp = BoundsPen(glyph_set)
            g.draw(bp)
            bbox = list(bp.bounds) if bp.bounds else None
            adv = getattr(g, 'width', 0) or 0
            cp = rev_cmap.get(name)
            sub_count = path.count('M')
            glyphs.append({
                "name": name,
                "unicode": cp,
                "char": chr(cp) if cp else None,
                "advance": adv,
                "bbox": bbox,
                "path": path,
                "subpaths": sub_count,
            })
        except Exception:
            continue
    return {
        "glyphs": glyphs,
        "upem": upem,
        "total": len(order),
        "shown": len(glyphs),
        "format": "glyf" if has_glyf else ("cff" if has_cff else "unknown"),
    }

import math

def _stroke_to_polygon(points, width):
    if not points:
        return []
    half = max(1.0, width / 2.0)
    if len(points) == 1:
        x, y = points[0]
        n = 16
        pts = []
        for i in range(n):
            ang = 2 * math.pi * i / n
            pts.append((x + half * math.cos(ang), y + half * math.sin(ang)))
        return pts
    n = len(points)
    left = []
    right = []
    for i in range(n):
        if i == 0:
            dx = points[1][0] - points[0][0]
            dy = points[1][1] - points[0][1]
        elif i == n - 1:
            dx = points[i][0] - points[i-1][0]
            dy = points[i][1] - points[i-1][1]
        else:
            dx = points[i+1][0] - points[i-1][0]
            dy = points[i+1][1] - points[i-1][1]
        ln = math.sqrt(dx*dx + dy*dy) or 1.0
        nx = -dy / ln
        ny = dx / ln
        x, y = points[i]
        left.append((x + nx * half, y + ny * half))
        right.append((x - nx * half, y - ny * half))
    cap_steps = 6
    start_caps = []
    fx, fy = points[0]
    sx, sy = points[1]
    sdx, sdy = sx - fx, sy - fy
    sln = math.sqrt(sdx*sdx + sdy*sdy) or 1.0
    sa = math.atan2(sdy, sdx)
    for i in range(1, cap_steps):
        ang = sa + math.pi/2 + math.pi * i / cap_steps
        start_caps.append((fx + half * math.cos(ang), fy + half * math.sin(ang)))
    end_caps = []
    ex, ey = points[-1]
    px, py = points[-2]
    edx, edy = ex - px, ey - py
    ea = math.atan2(edy, edx)
    for i in range(1, cap_steps):
        ang = ea - math.pi/2 + math.pi * i / cap_steps
        end_caps.append((ex + half * math.cos(ang), ey + half * math.sin(ang)))
    polygon = left + end_caps + list(reversed(right)) + start_caps
    area = 0.0
    m = len(polygon)
    for i in range(m):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % m]
        area += (x2 - x1) * (y2 + y1)
    if area > 0:
        polygon.reverse()
    return polygon

def _split_subpaths(value):
    out = []
    cur = []
    for entry in value:
        op = entry[0]
        if op == 'moveTo':
            if cur:
                out.append(cur)
            cur = [entry]
        else:
            if not cur:
                continue
            cur.append(entry)
    if cur:
        out.append(cur)
    return out

def _ensure_closed(subpath):
    if not subpath:
        return subpath
    last_op = subpath[-1][0]
    if last_op in ('closePath', 'endPath'):
        return subpath
    return subpath + [('closePath', ())]

def _has_drawing_ops(subpath):
    for e in subpath:
        if e[0] in ('lineTo', 'qCurveTo', 'curveTo'):
            return True
    return False

def _flatten_subpath(subpath, steps=10):
    pts = []
    last = (0.0, 0.0)
    start = None
    for entry in subpath:
        op = entry[0]
        args = entry[1] if len(entry) > 1 else ()
        if op == 'moveTo':
            if not args: continue
            last = args[0]
            start = last
            pts.append(last)
        elif op == 'lineTo':
            if not args: continue
            last = args[0]
            pts.append(last)
        elif op == 'qCurveTo':
            arr = list(args)
            if not arr: continue
            end = arr[-1]
            if end is None:
                offs = arr[:-1]
                if not offs: continue
                n = len(offs)
                for i in range(n):
                    a = offs[i]
                    b = offs[(i + 1) % n]
                    if a is None or b is None: continue
                    on = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
                    pts.append(on)
                if pts:
                    last = pts[-1]
            else:
                offs = arr[:-1]
                pt = last
                m = len(offs)
                for i in range(m):
                    c = offs[i]
                    if c is None: continue
                    nxt_on = end if i == m - 1 else ((c[0] + offs[i+1][0]) / 2.0, (c[1] + offs[i+1][1]) / 2.0)
                    for s in range(1, steps + 1):
                        t = s / steps
                        u = 1.0 - t
                        x = u*u*pt[0] + 2*u*t*c[0] + t*t*nxt_on[0]
                        y = u*u*pt[1] + 2*u*t*c[1] + t*t*nxt_on[1]
                        pts.append((x, y))
                    pt = nxt_on
                if m == 0:
                    pts.append(end)
                last = end
        elif op == 'curveTo':
            arr = list(args)
            if len(arr) >= 3:
                c1, c2, end = arr[0], arr[1], arr[2]
                pt = last
                for s in range(1, steps + 1):
                    t = s / steps
                    u = 1.0 - t
                    x = u**3*pt[0] + 3*u*u*t*c1[0] + 3*u*t*t*c2[0] + t**3*end[0]
                    y = u**3*pt[1] + 3*u*u*t*c1[1] + 3*u*t*t*c2[1] + t**3*end[1]
                    pts.append((x, y))
                last = end
        elif op in ('closePath', 'endPath'):
            if start is not None and (not pts or pts[-1] != start):
                pts.append(start)
    return pts

def _point_in_polygon(point, polygon):
    n = len(polygon)
    if n < 3:
        return False
    x, y = point
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        denom = (yj - yi) if (yj - yi) != 0 else 1e-12
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / denom + xi):
            inside = not inside
        j = i
    return inside

def _polygon_centroid(polygon):
    if not polygon:
        return (0.0, 0.0)
    sx = sum(p[0] for p in polygon)
    sy = sum(p[1] for p in polygon)
    n = len(polygon)
    return (sx / n, sy / n)

def _representative_point(polygon):
    if not polygon:
        return None
    c = _polygon_centroid(polygon)
    if _point_in_polygon(c, polygon):
        return c
    return polygon[0]

def _bbox_of_polygon(polygon):
    if not polygon:
        return None
    xs = [p[0] for p in polygon]
    ys = [p[1] for p in polygon]
    return (min(xs), min(ys), max(xs), max(ys))

def _detect_inner_indices(subs):
    polys = [_flatten_subpath(s) for s in subs]
    bboxes = [_bbox_of_polygon(p) for p in polys]
    is_inner = [False] * len(subs)
    for i in range(len(subs)):
        if not polys[i]:
            continue
        rep = _representative_point(polys[i])
        if rep is None:
            continue
        bi = bboxes[i]
        for j in range(len(subs)):
            if i == j or not polys[j]:
                continue
            bj = bboxes[j]
            if bi and bj:
                if not (bj[0] <= bi[0] and bj[1] <= bi[1] and bj[2] >= bi[2] and bj[3] >= bi[3]):
                    continue
            if _point_in_polygon(rep, polys[j]):
                is_inner[i] = True
                break
    return is_inner

def _solidify_recording(value, glyph_set, manual_keep=None):
    subs = _split_subpaths(value)
    subs = [s for s in subs if _has_drawing_ops(s)]
    if len(subs) == 0:
        return None
    if manual_keep is not None:
        keep_set = set(manual_keep)
        kept = [s for i, s in enumerate(subs) if i in keep_set]
        if len(kept) == len(subs) or len(kept) == 0:
            if len(kept) == len(subs):
                return None
            return None
        flat = []
        for sp in kept:
            flat.extend(_ensure_closed(sp))
        return flat
    if len(subs) <= 1:
        return None
    is_inner = _detect_inner_indices(subs)
    keep = [_ensure_closed(s) for k, s in zip(is_inner, subs) if not k]
    if len(keep) == len(subs):
        return None
    if not keep:
        return None
    flat = []
    for sp in keep:
        flat.extend(sp)
    return flat

def _subpath_to_svg(subpath):
    pts_steps = 1
    out = []
    last = (0.0, 0.0)
    start = None
    for entry in subpath:
        op = entry[0]
        args = entry[1] if len(entry) > 1 else ()
        if op == 'moveTo':
            if not args: continue
            x, y = args[0]
            out.append(f"M{x:.1f},{y:.1f}")
            last = args[0]; start = last
        elif op == 'lineTo':
            if not args: continue
            x, y = args[0]
            out.append(f"L{x:.1f},{y:.1f}")
            last = args[0]
        elif op == 'qCurveTo':
            arr = list(args)
            end = arr[-1] if arr else None
            if end is None:
                offs = arr[:-1]
                n = len(offs)
                if n == 0: continue
                first_on = ((offs[-1][0] + offs[0][0]) / 2.0, (offs[-1][1] + offs[0][1]) / 2.0)
                out.append(f"M{first_on[0]:.1f},{first_on[1]:.1f}")
                start = first_on; last = first_on
                for i in range(n):
                    c = offs[i]
                    nxt_on = ((c[0] + offs[(i+1) % n][0]) / 2.0, (c[1] + offs[(i+1) % n][1]) / 2.0)
                    out.append(f"Q{c[0]:.1f},{c[1]:.1f} {nxt_on[0]:.1f},{nxt_on[1]:.1f}")
                    last = nxt_on
            else:
                offs = arr[:-1]
                m = len(offs)
                pt = last
                for i in range(m):
                    c = offs[i]
                    nxt_on = end if i == m - 1 else ((c[0] + offs[i+1][0]) / 2.0, (c[1] + offs[i+1][1]) / 2.0)
                    out.append(f"Q{c[0]:.1f},{c[1]:.1f} {nxt_on[0]:.1f},{nxt_on[1]:.1f}")
                    pt = nxt_on
                if m == 0:
                    out.append(f"L{end[0]:.1f},{end[1]:.1f}")
                last = end
        elif op == 'curveTo':
            arr = list(args)
            if len(arr) >= 3:
                c1, c2, end = arr[0], arr[1], arr[2]
                out.append(f"C{c1[0]:.1f},{c1[1]:.1f} {c2[0]:.1f},{c2[1]:.1f} {end[0]:.1f},{end[1]:.1f}")
                last = end
        elif op in ('closePath', 'endPath'):
            out.append("Z")
    return ''.join(out)

def get_glyph_subpaths_py(font_bytes, glyph_name):
    font = TTFont(BytesIO(font_bytes))
    glyph_set = font.getGlyphSet()
    if glyph_name not in glyph_set:
        return {"success": False, "error": "Glyph not found"}
    upem = font['head'].unitsPerEm if 'head' in font else 1000
    is_composite = False
    if 'glyf' in font:
        try:
            if font['glyf'][glyph_name].isComposite():
                is_composite = True
        except Exception:
            pass
    rec = RecordingPen()
    glyph_set[glyph_name].draw(rec)
    subs = _split_subpaths(rec.value)
    subs = [s for s in subs if _has_drawing_ops(s)]
    if not subs:
        return {"success": True, "subpaths": [], "upem": upem, "composite": is_composite, "auto_inner": []}
    is_inner = _detect_inner_indices(subs) if len(subs) > 1 else [False]
    out = []
    for i, sp in enumerate(subs):
        poly = _flatten_subpath(sp)
        bb = _bbox_of_polygon(poly)
        out.append({
            "index": i,
            "path": _subpath_to_svg(sp),
            "bbox": list(bb) if bb else None,
            "is_inner_auto": bool(is_inner[i]) if i < len(is_inner) else False,
            "ops": len(sp),
        })
    return {"success": True, "subpaths": out, "upem": upem, "composite": is_composite, "auto_inner": [bool(x) for x in is_inner]}

def _replay(pen, recording):
    for entry in recording:
        op = entry[0]
        args = entry[1] if len(entry) > 1 else ()
        getattr(pen, op)(*args)

def _add_solid_to_names_py(font):
    if 'name' not in font:
        return 0
    name_table = font['name']
    changed = 0
    for record in name_table.names:
        if record.nameID not in (1, 3, 4, 6, 16, 17):
            continue
        try:
            old = record.toUnicode()
        except Exception:
            continue
        if 'solid' in old.lower():
            continue
        new = (old + '-Solid') if record.nameID == 6 else (old + ' Solid')
        try:
            if record.platformID == 3:
                record.string = new.encode('utf_16_be')
            elif record.platformID == 1:
                record.string = new.encode('mac_roman', errors='ignore')
            else:
                record.string = new.encode('utf-8', errors='ignore')
            changed += 1
        except Exception:
            pass
    return changed

def _strokes_to_recording(strokes):
    rec = []
    for stroke in strokes or []:
        pts = stroke.get('points') if isinstance(stroke, dict) else None
        if not pts: continue
        w = stroke.get('width', 50) if isinstance(stroke, dict) else 50
        poly = _stroke_to_polygon([tuple(p) for p in pts], float(w))
        if len(poly) < 3:
            continue
        rec.append(('moveTo', (poly[0],)))
        for p in poly[1:]:
            rec.append(('lineTo', (p,)))
        rec.append(('closePath', ()))
    return rec

def make_solid_py(font_bytes, glyph_names, manual_overrides=None, extra_strokes=None):
    font = TTFont(BytesIO(font_bytes))
    target = set(glyph_names) if glyph_names else set()
    overrides = manual_overrides or {}
    strokes_map = extra_strokes or {}
    all_targets = set(target) | set(strokes_map.keys())
    has_glyf = 'glyf' in font
    has_cff = 'CFF ' in font or 'CFF2' in font
    if not has_glyf and not has_cff:
        return {"success": False, "error": "Font has no glyph outlines"}
    if has_cff and not HAS_T2_PEN:
        return {"success": False, "error": "CFF support unavailable in this build"}

    glyph_set = font.getGlyphSet()
    order = set(font.getGlyphOrder() or [])
    names = [n for n in all_targets if n in order]
    if not names:
        return {"success": False, "error": "No matching glyphs"}

    affected = 0
    skipped = 0
    unchanged = 0

    if has_glyf:
        glyf = font['glyf']
        has_gvar = 'gvar' in font
        for name in names:
            try:
                rec = RecordingPen()
                glyph_set[name].draw(rec)
                in_target = name in target
                manual_keep = overrides.get(name) if in_target else None
                if in_target:
                    new_rec = _solidify_recording(rec.value, glyph_set, manual_keep)
                else:
                    new_rec = None
                strokes_for = strokes_map.get(name)
                stroke_rec = _strokes_to_recording(strokes_for) if strokes_for else []
                if new_rec is None and not stroke_rec:
                    unchanged += 1
                    continue
                base = new_rec if new_rec is not None else list(rec.value)
                final = base + stroke_rec
                tt_pen = TTGlyphPen(None)
                _replay(tt_pen, final)
                glyf[name] = tt_pen.glyph()
                if has_gvar:
                    try:
                        gvar_tbl = font['gvar']
                        if hasattr(gvar_tbl, 'variations') and name in gvar_tbl.variations:
                            del gvar_tbl.variations[name]
                    except Exception:
                        pass
                affected += 1
            except Exception:
                skipped += 1
    else:
        cff_table = font['CFF '] if 'CFF ' in font else font['CFF2']
        top_dict = cff_table.cff.topDictIndex[0]
        char_strings = top_dict.CharStrings
        for name in names:
            if name not in char_strings:
                skipped += 1
                continue
            try:
                rec = RecordingPen()
                glyph_set[name].draw(rec)
                in_target = name in target
                manual_keep = overrides.get(name) if in_target else None
                if in_target:
                    new_rec = _solidify_recording(rec.value, glyph_set, manual_keep)
                else:
                    new_rec = None
                strokes_for = strokes_map.get(name)
                stroke_rec = _strokes_to_recording(strokes_for) if strokes_for else []
                if new_rec is None and not stroke_rec:
                    unchanged += 1
                    continue
                base = new_rec if new_rec is not None else list(rec.value)
                final = base + stroke_rec
                width = getattr(glyph_set[name], 'width', 0) or 0
                t2 = T2CharStringPen(width, glyph_set)
                _replay(t2, final)
                char_strings[name] = t2.getCharString(private=char_strings[name].private)
                affected += 1
            except Exception:
                skipped += 1

    name_changes = _add_solid_to_names_py(font)
    out = BytesIO()
    font.save(out)
    return {
        "success": True,
        "bytes": out.getvalue(),
        "affected": affected,
        "skipped": skipped,
        "unchanged": unchanged,
        "name_changes": name_changes,
    }
