# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Tracking box (OFF / ON), a row of the focus category, saved in Z30/WL.CFG (tag AAR1);
read by the auto-arm IMU tick (features/photo/auto_arm.py).

Experimental (integration branch, docs/unified-af.md). Default OFF (review of PR 37,
item 3): a fresh camera behaves as stock until the row is switched on. The stored value
is the row (0 OFF, 1 ON); a value over 1 reads as OFF. The pattern follows
af_tracker_ui.py; only the names, the default and the row mapping differ.
"""
import struct
from ...assembly import constant as c, invoke as n, assemble
from ..menu.ui import list_top
from ..menu.slots import AARM_BLOCKS as BLOCKS

PAGE_INDEX = 986   # 978..984 feature pages, 985 effects; 986/987 are also the card Mods pages (mods_ui), so auto-arm refuses mods (framework.add)
OFF, ON = range(2)
LABELS = ('OFF', 'ON')
ROWS = len(LABELS)
DEFAULT = OFF
# No free text slot is left: the page borrows the module host block (menu/slots.py AARM_BLOCKS):
# the page title and its root-row label show the same words and share one slot; the rows
# take scattered slots through LABEL_SLOTS / MARK_SLOTS, as focus_lock_ui does.
TITLE_SLOT = ROOT_SLOT = BLOCKS['aarm'][0]
CURRENT_SLOT = BLOCKS['aarm2'][0]
LABEL_SLOTS = (BLOCKS['aarm3'][0], BLOCKS['aarm4'][0])
MARK_SLOTS = (BLOCKS['aarm5'][0], BLOCKS['aarm6'][0])
LABEL_SLOT, MARK_SLOT = LABEL_SLOTS[0], MARK_SLOTS[0]
MAGIC = 0x31524141  # AAR1
TITLE = 'Tracking box'
SIZES = dict(aarm_get=96, aarm_choice=96, aarm_labels=384, aarm_open=160,
             aarm_action=320, aarm_save=640, aarm_restore=640, aarm_close=128)
# state words after the record (auto_arm.py): ms the screen has been idle since (0 = not idle),
# ms of the last enter-tracking call
IDLE_SINCE = 12
LAST_CALL = 16


def prepare(plan, f, resources, allocation_size):
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset, state_offset = allocation_size, allocation_size + 44
    strings = {k: resources.alloc(v) for k, v in dict(title=TITLE, empty='', mark='*').items()}
    strings['labels'] = [resources.alloc(s) for s in LABELS]
    labels = plan.alloc(struct.pack(f'<{ROWS}I', *strings['labels']))
    path = plan.alloc(b'A:\\WL-AARM.CFG\0')
    call = lambda name: n(f[name])
    from ..sound.settings import settings_code
    persistence = settings_code(f, path, state_get='aarm_get', close='aarm_close',
        magic=MAGIC, enabled_offset=8, selected_offset=0, fd_offset=4,
        enabled_max=0, selected_max=ROWS - 1, load_sound=False)
    codes = {new: persistence[old] for old, new in (
        ('save_settings', 'aarm_save'), ('restore_settings', 'aarm_restore'),
        ('settings_close', 'aarm_close'))}
    codes['aarm_get'] = f'''push {{r4,lr}};{call('get')}cmp r0,#0;beq done;
        {c('r1',state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'''
    # The saved row, restored on first use from any task; OFF without state. The tick asks for it
    # once from the IMU task 3 s after boot when nothing else has created the state (auto_arm.py).
    codes['aarm_choice'] = f'''push {{r4,lr}};{call('ensure')}
        {call('aarm_get')}movs r4,#{DEFAULT};cmp r0,#0;beq done;
        ldr r4,[r0];cmp r4,#{ROWS - 1};it hi;movhi r4,#{OFF};
        done:mov r0,r4;pop {{r4,pc}};'''
    # Two rows on scattered slots, written one by one (no base + row arithmetic).
    row_text = ''.join(f'''{c('r0',strings['labels'][r])}{c('r1',LABEL_SLOTS[r])};movs r2,#0;{call('text')}
        {c('r0',strings['empty'])}cmp r4,#{r};bne put{r};{c('r0',strings['mark'])}
        put{r}:{c('r1',MARK_SLOTS[r])};movs r2,#0;{call('text')}''' for r in range(ROWS))
    codes['aarm_labels'] = f'''push {{r4-r6,lr}};
        {c('r0',strings['title'])}{c('r1',TITLE_SLOT)};movs r2,#0;{call('text')}
        {call('aarm_get')}movs r4,#0;cmp r0,#0;beq ready;ldr r4,[r0];cmp r4,#{ROWS - 1};it hi;movhi r4,#0;
        ready:{row_text}
        {c('r0',labels)}ldr r0,[r0,r4,lsl #2];{c('r1',CURRENT_SLOT)};movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4-r6,pc}};'''
    codes['aarm_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;{list_top(page_offset)}
        movs r0,#2;{c('r1',PAGE_INDEX)}{n(0x1045f732)}
        {call('get')}{c('r1',page_offset)}add r0,r0,r1;
        AARM_IDS;ldr r1,[r1];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4,pc}};'''
    codes['aarm_action'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;cmp r5,#{ROWS - 1};bhi done;
        {call('aarm_get')}cmp r0,#0;beq done;str r5,[r0];dmb ish;
        {call('aarm_save')}cmp r0,#1;beq root;
        mov r0,r4;{call('show_error')}b done;
        root:mov r0,r4;{call('page_return')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''
    plan.aarm_choice = f['aarm_choice']
    plan.aarm_get = f['aarm_get']
    return dict(page_offset=page_offset, state_offset=state_offset,
                allocation_size=state_offset + 24, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack(f'<{ROWS}I', *identifiers))
    extension['codes']['aarm_open'] = extension['codes']['aarm_open'].replace('AARM_IDS;', c('r1', ids))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['auto_arm_control'] = dict(
        default='OFF', page_index=PAGE_INDEX, page_offset=extension['page_offset'],
        state_offset=extension['state_offset'], settings_file='Z30/WL.CFG (tag AAR1)',
        selections={'0': 'OFF (stock)', '1': 'ON (tracking box up when idle)'},
        stored_value='row', choice=hex(f['aarm_choice'] | 1),
        restore_policy='Restored on first use from any task (aarm_choice runs ensure), at the latest by the IMU tick 3 s after boot; OFF without state',
        functions={k: hex(f[k] | 1) for k in SIZES})
