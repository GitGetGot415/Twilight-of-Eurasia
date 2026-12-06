import pygame
import os
import asyncio
import traceback
from datetime import datetime
import data.constants as c
from data import queries
from data.map.save_text import dump_save_text


async def save_map_data(self, save_name=None, *, overwrite=False, save_path=None, geometry=None):
    """Saves logical data and visual state. Runs as a background coroutine (see
    data.platform.run_background) so a 'Saving...' screen can be shown instead
    of freezing the window while the files and images are written."""
    try:
        # --- CONDITIONAL PATH LOGIC ---
        if save_path is not None:
            # Only the UI's explicit destination choice bypasses the default roots.
            save_path = os.path.abspath(save_path)
            save_name = os.path.basename(save_path)
            os.makedirs(save_path, exist_ok=overwrite)
        else:
            # Standard Game Save
            if not save_name:
                save_name = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            save_path = os.path.join(c.SAVES_DIR, save_name)
            os.makedirs(save_path, exist_ok=True)

        queries.scrub_default_images(self.world.nation_data)

        # 1. Consolidated Data Structure
        # map_data.json now carries the full current province state.
        save_dict = queries.build_save_dict(
            self, include_provinces=False, compact_nations=True)
        self.session.progress["save"].completed = 1
        await asyncio.sleep(0)

        # Indented JSON makes saves and scenario exports easy to inspect and
        # diff. Short lists and objects stay on one line to keep files smaller.
        with open(os.path.join(save_path, "meta.json"), "w") as f:
            f.write(dump_save_text(save_dict))
        self.session.progress["save"].completed = 2
        await asyncio.sleep(0)

        # Structural map and current province state, so the save is self-contained.
        if geometry is None:
            geometry = (queries.build_map_data_save(self), self.id_map)
        provinces, id_map = geometry
        with open(os.path.join(save_path, "map_data.json"), "w") as f:
            f.write(dump_save_text(provinces))
        self.session.progress["save"].completed = 3
        await asyncio.sleep(0)

        # Political and cores surfaces are derived from map/province data and
        # regenerated during Map initialization, so only these images are saved.
        pygame.image.save(self.terrain_map, os.path.join(save_path, "terrain.png"))
        pygame.image.save(id_map, os.path.join(save_path, "id_map.png"))
        self.session.progress["save"].completed = 4

        self.show_feedback(f"Saved: {save_name} to {save_path}")
        return save_path
    except Exception as e:
        print(f"SAVE FAILED:\n{traceback.format_exc()}")
        self.show_feedback(f"Save failed: {e}")
    finally:
        self.session.is_saving = False
