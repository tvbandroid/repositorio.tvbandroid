# -*- coding: utf-8 -*-
# AtresDaily, Copyright (C) 2024-2026 RubénSDFA1laberot (github.com/fullstackcurso)
# Licencia: Consulta el archivo LICENSE para mas detalles.
import sys
import os
import json
import urllib.parse
import xbmc
import xbmcgui
import xbmcplugin
import xbmcaddon
import xbmcvfs
import core_settings

# Se calculan al primer uso.
_cats_file = None

def _get_cats_file():
    global _cats_file
    if _cats_file is None:
        profile = xbmcvfs.translatePath(xbmcaddon.Addon().getAddonInfo('profile'))
        if not os.path.exists(profile): os.makedirs(profile)
        _cats_file = os.path.join(profile, 'custom_categories.json')
    return _cats_file

def _u(**kwargs):
    return sys.argv[0] + "?" + urllib.parse.urlencode(kwargs)

def _handle():
    return int(sys.argv[1])

def _media(nombre):
    return os.path.join(xbmcaddon.Addon().getAddonInfo('path'), 'resources', 'media', nombre)

def load_cats():
    f = _get_cats_file()
    if not os.path.exists(f): return {}
    try:
        with open(f, 'r', encoding='utf-8') as fp:
            return json.load(fp)
    except Exception: return {}

def save_cats(data):
    f = _get_cats_file()
    if not core_settings.atomic_write_json(f, data, ensure_ascii=False):
        xbmc.log("[AtresDaily] Error guardando categorías", xbmc.LOGWARNING)


def main_menu():
    """Muestra la lista de categorías creadas por el usuario"""
    cats = load_cats()
    h = _handle()
    
    li = xbmcgui.ListItem(label="[COLOR green]+ CREAR NUEVA CATEGORÍA[/COLOR]")
    li.setArt({'icon': _media('carpeta_nueva.png')})
    xbmcplugin.addDirectoryItem(handle=h, url=_u(action="cat_create"), listitem=li, isFolder=False)
    
    # Top Semanal (categoría fija, no borrable)
    li = xbmcgui.ListItem(label="[COLOR orange]Top Semanal[/COLOR]")
    li.setArt({'icon': _media('tmdb_trending_week.png')})
    li.setInfo('video', {'plot': 'Los 50 vídeos más trending de la semana en español.'})
    xbmcplugin.addDirectoryItem(handle=h, url=_u(action="trending"), listitem=li, isFolder=True)
    
    for name in sorted(cats.keys()):
        num_items = len(cats[name])
        li = xbmcgui.ListItem(label=f"{name} [COLOR gray]({num_items})[/COLOR]")
        li.setArt({'icon': _media('carpeta.png')})
        
        # Menú de contexto, Borrar / Renombrar
        cm = [
            ("Renombrar Categoría", f"RunPlugin({_u(action='cat_rename', name=name)})"),
            ("Borrar Categoría", f"RunPlugin({_u(action='cat_delete', name=name)})")
        ]
        li.addContextMenuItems(cm)
        
        xbmcplugin.addDirectoryItem(handle=h, url=_u(action="cat_view", name=name), listitem=li, isFolder=True)
    
    # Copia de seguridad
    _addon_path = xbmcaddon.Addon().getAddonInfo('path')
    li = xbmcgui.ListItem(label="[COLOR cyan]Backup[/COLOR]")
    li.setArt({'icon': os.path.join(_addon_path, 'resources', 'media', 'adv_backup.png')})
    li.setInfo('video', {'plot': "Exporta o importa tus categorías."})
    xbmcplugin.addDirectoryItem(handle=h, url=_u(action="cat_backup_menu"), listitem=li, isFolder=True)
        
    xbmcplugin.endOfDirectory(h)

def cat_backup_menu():
    h = _handle()
    _addon_path = xbmcaddon.Addon().getAddonInfo('path')
    li = xbmcgui.ListItem(label="[COLOR cyan]Exportar Categorías...[/COLOR]")
    li.setArt({'icon': os.path.join(_addon_path, 'resources', 'media', 'backup_export.png')})
    li.setInfo('video', {'plot': "Guarda tus categorías en un archivo JSON para compartirlas o hacer una copia de seguridad."})
    xbmcplugin.addDirectoryItem(handle=h, url=_u(action="cat_export"), listitem=li, isFolder=False)

    li = xbmcgui.ListItem(label="[COLOR cyan]Importar Categorías...[/COLOR]")
    li.setArt({'icon': os.path.join(_addon_path, 'resources', 'media', 'backup_restore.png')})
    li.setInfo('video', {'plot': "Carga categorías desde un archivo JSON. Puedes fusionarlas con las existentes o reemplazarlas."})
    xbmcplugin.addDirectoryItem(handle=h, url=_u(action="cat_import"), listitem=li, isFolder=False)
    xbmcplugin.endOfDirectory(h)

def create_category():
    kb = xbmc.Keyboard('', 'Nombre de la nueva categoría')
    kb.doModal()
    if kb.isConfirmed():
        name = kb.getText().strip()
        if not name: return
        
        cats = load_cats()
        if name in cats:
            xbmcgui.Dialog().notification("AtresDaily", "La categoría ya existe", xbmcgui.NOTIFICATION_ERROR)
            return
            
        cats[name] = []
        save_cats(cats)
        xbmc.executebuiltin("Container.Refresh")

def delete_category(name):
    if not name: return
    if not xbmcgui.Dialog().yesno("Borrar Categoría", f"¿Estás seguro de borrar '{name}'?\nSe perderá la organización de los elementos dentro."):
        return
        
    cats = load_cats()
    if name in cats:
        del cats[name]
        save_cats(cats)
        import time; time.sleep(0.2)
        xbmc.executebuiltin("Container.Refresh")
    else:
        xbmcgui.Dialog().notification("AtresDaily", f"Error: Categoría '{name}' no encontrada", xbmcgui.NOTIFICATION_ERROR)

def rename_category(name):
    if not name: return
    kb = xbmc.Keyboard(name, 'Renombrar categoría')
    kb.doModal()
    if kb.isConfirmed():
        new_name = kb.getText().strip()
        if not new_name or new_name == name: return
        
        cats = load_cats()
        if new_name in cats:
            xbmcgui.Dialog().notification("AtresDaily", "Ya existe una categoría con ese nombre", xbmcgui.NOTIFICATION_ERROR)
            return
            
        items = cats.get(name, [])
        del cats[name]
        cats[new_name] = items
        save_cats(cats)
        xbmc.executebuiltin("Container.Refresh")

def view_category(name):
    """Lista los elementos guardados en una categoría y los busca al hacer clic"""
    if not name:
        xbmcplugin.endOfDirectory(_handle(), succeeded=False)
        return

    cats = load_cats()
    items = cats.get(name, [])
    h = _handle()
    
    if not items:
        li = xbmcgui.ListItem(label="[COLOR gray]Categoría vacía. Añade elementos desde el historial.[/COLOR]")
        li.setArt({'icon': _media('info.png')})
        xbmcplugin.addDirectoryItem(handle=h, url="", listitem=li, isFolder=False)
    else:
        icon = _media('busqueda.png')
        for q in items:
            li = xbmcgui.ListItem(label=q)
            li.setArt({'icon': icon, 'thumb': icon})

            cm = []
            cm.append(("Buscar en webs de torrent", f"RunPlugin({_u(action='elementum_search_prompt', q=q)})"))
            cm.append(("Mover a otra categoría...", f"RunPlugin({_u(action='cat_move_item', from_cat=name, q=q)})"))
            cm.append(("Quitar de esta categoría", f"RunPlugin({_u(action='cat_remove_item', cat=name, q=q)})"))
            li.addContextMenuItems(cm)
            
            xbmcplugin.addDirectoryItem(handle=h, url=_u(action="search", url=q, direct='true'), listitem=li, isFolder=True)
            
    xbmcplugin.endOfDirectory(h)

def add_item_dialog(q):
    """Muestra un diálogo para añadir 'q' a una categoría"""
    if not q: return
    
    cats = load_cats()
    
    if not cats:
        if xbmcgui.Dialog().yesno("Sin Categorías", "No tienes categorías creadas.\n¿Quieres crear una ahora?"):
            create_category()
            cats = load_cats()
            if not cats: return
        else:
            return

    cat_names = sorted(cats.keys())
    
    sel = xbmcgui.Dialog().select(f"Añadir '{q}' a...", cat_names)
    if sel < 0: return
    
    target_cat = cat_names[sel]
    
    if q not in cats[target_cat]:
        cats[target_cat].append(q)
        save_cats(cats)
        xbmcgui.Dialog().notification("AtresDaily", f"Añadido a '{target_cat}'", xbmcgui.NOTIFICATION_INFO)
    else:
        xbmcgui.Dialog().notification("AtresDaily", "Ya estaba en esa categoría", xbmcgui.NOTIFICATION_INFO)
    
    return True

def remove_item(cat, q):
    if not cat or not q: return
    cats = load_cats()
    if cat in cats and q in cats[cat]:
        cats[cat].remove(q)
        save_cats(cats)
        xbmc.executebuiltin("Container.Refresh")

def move_item(from_cat, q):
    """Mueve un elemento de una categoría a otra"""
    if not from_cat or not q: return
    
    cats = load_cats()
    
    other_cats = [c for c in sorted(cats.keys()) if c != from_cat]
    
    if not other_cats:
        xbmcgui.Dialog().notification("AtresDaily", "No hay otras categorías", xbmcgui.NOTIFICATION_INFO)
        return
    
    sel = xbmcgui.Dialog().select(f"Mover '{q}' a...", other_cats)
    if sel < 0: return
    
    target_cat = other_cats[sel]
    
    # Quitar del origen
    if from_cat in cats and q in cats[from_cat]:
        cats[from_cat].remove(q)
    
    if q not in cats[target_cat]:
        cats[target_cat].append(q)
    
    save_cats(cats)
    xbmcgui.Dialog().notification("AtresDaily", f"Movido a '{target_cat}'", xbmcgui.NOTIFICATION_INFO)
    xbmc.executebuiltin("Container.Refresh")

def export_categories():
    """Exporta las categorías a un archivo JSON"""
    import time
    
    cats = load_cats()
    if not cats:
        xbmcgui.Dialog().notification("AtresDaily", "No hay categorías para exportar", xbmcgui.NOTIFICATION_INFO)
        return
    
    ts = time.strftime("%Y%m%d_%H%M")
    default_name = f"atresdaily_categorias_{ts}.json"
    
    d = xbmcgui.Dialog().browse(3, 'Guardar Categorías', 'files', '', False, False, default_name)
    if not d: return
    
    if os.path.isdir(d):
        d = os.path.join(d, default_name)
    elif not d.lower().endswith(".json"):
        d += ".json"
    
    if core_settings.atomic_write_json(d, cats, ensure_ascii=False, indent=2):
        total_items = sum(len(v) for v in cats.values())
        xbmcgui.Dialog().ok("Exportar Categorías", f"Guardado correctamente:\n{os.path.basename(d)}\n\nCategorías: {len(cats)}\nElementos: {total_items}")
    else:
        xbmcgui.Dialog().ok("Error", "No se pudo guardar el archivo.\nComprueba permisos y espacio en disco.")

def import_categories():
    """Importa categorías desde un archivo JSON"""
    f = xbmcgui.Dialog().browse(1, 'Seleccionar archivo de categorías', 'files', '.json', False, False, '')
    if not f: return
    
    try:
        with open(f, 'r', encoding='utf-8') as fp:
            new_cats = json.load(fp)
        
        if not isinstance(new_cats, dict):
            xbmcgui.Dialog().ok("Error", "El archivo no tiene el formato correcto.")
            return
        
        opts = ["Fusionar con las existentes", "Reemplazar todas"]
        sel = xbmcgui.Dialog().select("¿Cómo importar?", opts)
        if sel < 0: return
        
        if sel == 0:
            # Fusionar
            existing = load_cats()
            for cat_name, items in new_cats.items():
                if cat_name in existing:
                    # Añadir items que no existan
                    for item in items:
                        if item not in existing[cat_name]:
                            existing[cat_name].append(item)
                else:
                    existing[cat_name] = items
            save_cats(existing)
            xbmcgui.Dialog().notification("AtresDaily", "Categorías fusionadas", xbmcgui.NOTIFICATION_INFO)
        else:
            # Reemplazar
            save_cats(new_cats)
            xbmcgui.Dialog().notification("AtresDaily", "Categorías reemplazadas", xbmcgui.NOTIFICATION_INFO)
        
        xbmc.executebuiltin("Container.Refresh")
        
    except Exception as e:
        xbmcgui.Dialog().ok("Error", str(e))
