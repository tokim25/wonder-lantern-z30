# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Format protection page: OFF / ON (OFF by default), an experimental row, saved in Z30/WL.CFG (tag
WLK1). docs/format-keep.md. The page's state block is struct state of modules/format_keep/format_keep.c."""
from ..menu.page import ListPage, Option, Save, own_slots

PAGE_INDEX = 956
LABELS = ('OFF', 'ON')
MAGIC = 0x314B4C57  # WLK1
STATE_BYTES = 48   # struct state
PAGE = ListPage('keep', PAGE_INDEX, 'Format protection', map(Option, LABELS), choice='ensure',
                slots=own_slots('keep'), save=Save(MAGIC, 'WL-KEEP.CFG'), state_bytes=STATE_BYTES)


def prepare(plan, f, resources, allocation_size):
    page = PAGE.prepare(plan, f, resources, allocation_size)
    plan.keep_choice, plan.keep_get = f['keep_choice'], f['keep_get']
    return page


def finish(plan, f, extension, identifiers):
    plan.features['format_keep_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default=LABELS[0],
        settings_file='Z30/WL.CFG (tag WLK1)', selections=dict(enumerate(LABELS)), camera_verified=False)
