# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Tracking box (OFF / ON), a row of the photo category, saved in Z30/WL.CFG (tag AAR1);
read by the auto-arm IMU tick (features/photo/auto_arm.py).

Experimental (integration branch, docs/unified-af.md). Default OFF (review of PR 37,
item 3): a fresh camera behaves as stock until the row is switched on. The stored value
is the row (0 OFF, 1 ON); a value over 1 reads as OFF. aarm_choice returns the row.
"""
from ..menu.page import ListPage, Option, Save, own_slots

PAGE_INDEX = 986   # also the card Mods list (mods_ui), so auto-arm refuses mods (menu/framework.add)
OFF, ON = range(2)
LABELS = ('OFF', 'ON')
DEFAULT = OFF
MAGIC = 0x31524141  # AAR1
# state words after the record (auto_arm.py): ms the screen has been idle since (0 = not idle),
# ms of the last enter-tracking call
IDLE_SINCE = 12
LAST_CALL = 16
STATE_BYTES = 24
PAGE = ListPage('aarm', PAGE_INDEX, 'Tracking box', map(Option, LABELS), default=DEFAULT, choice='ensure',
                slots=own_slots('aarm'), save=Save(MAGIC, 'WL-AARM.CFG'), state_bytes=STATE_BYTES)


def prepare(plan, f, resources, allocation_size):
    # The tick asks for the row once from the IMU task 3 s after boot when nothing else has
    # created the state (auto_arm.py).
    page = PAGE.prepare(plan, f, resources, allocation_size)
    plan.aarm_choice, plan.aarm_get = f['aarm_choice'], f['aarm_get']
    return page


def finish(plan, f, extension, identifiers):
    plan.features['auto_arm_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default='OFF', settings_file='Z30/WL.CFG (tag AAR1)',
        selections={'0': 'OFF (stock)', '1': 'ON (tracking box up when idle)'}, stored_value='row',
        restore_policy='Restored on first use from any task (aarm_choice runs ensure), at the latest by the IMU tick 3 s after boot; OFF without state')
