#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TXT to EPUB Converter (Kivy / Android / Desktop)
智能小说TXT转EPUB转换器
支持中文字体、Android权限适配、纯Python EPUB 3/2生成、异步多线程转换
"""

import os
import sys
import re
import zipfile
import threading
import uuid
from pathlib import Path
from dataclasses import dataclass
from typing import List, Dict

# ============ 1. 中文字体全局注册 ============
from kivy.core.text import LabelBase, DEFAULT_FONT
from kivy.utils import platform, escape_markup
from kivy.metrics import dp, sp


def _windows_ui_fonts():
    """Windows 优先使用系统自带的微软雅黑：笔画比黑体细腻，界面更耐看。"""
    if platform != 'win':
        return []
    font_dir = os.path.join(os.environ.get('WINDIR', 'C:/Windows'), 'Fonts')
    return [
        (os.path.join(font_dir, 'msyh.ttc'), os.path.join(font_dir, 'msyhbd.ttc')),
        (os.path.join(font_dir, 'msyh.ttf'), os.path.join(font_dir, 'msyhbd.ttf')),
    ]


def setup_chinese_font():
    """查找并注册中文字体，解决 Kivy 中文豆腐块乱码问题"""
    possible_fonts = [
        # 项目内自带字体：思源黑体（Noto Sans SC），SIL OFL 开源许可，见 fonts/OFL.txt
        os.path.join(os.path.dirname(__file__), 'fonts', 'NotoSansSC-Regular.otf'),
        os.path.join(os.path.dirname(__file__), 'fonts', 'font.ttf'),
        # Android 系统自带中文字体
        '/system/fonts/NotoSansSC-Regular.otf',
        '/system/fonts/NotoSansCJK-Regular.ttc',
        '/system/fonts/DroidSansFallback.ttf',
        '/system/fonts/SourceHanSansCN-Regular.otf',
        # Windows 系统自带字体
        'C:/Windows/Fonts/simhei.ttf',
        'C:/Windows/Fonts/msyh.ttc',
        'C:/Windows/Fonts/msyh.ttf',
        'C:/Windows/Fonts/simsun.ttc',
        # Linux / Mac 常见字体
        '/usr/share/fonts/truetype/wqy/wqy-microhei.ttc',
        '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
        '/System/Library/Fonts/PingFang.ttc',
    ]
    candidates = _windows_ui_fonts() + [(path, None) for path in possible_fonts]

    for font_path, bold_path in candidates:
        if os.path.exists(font_path):
            try:
                if bold_path and os.path.exists(bold_path):
                    LabelBase.register(DEFAULT_FONT, font_path, fn_bold=bold_path)
                else:
                    LabelBase.register(DEFAULT_FONT, font_path)
                print(f"[Font] 成功加载中文字体: {font_path}")
                return font_path
            except Exception as e:
                print(f"[Font] 加载字体失败 {font_path}: {e}")

    print("[Font] 警告: 未找到中文字体，界面中文可能会显示异常")
    return None

CHOSEN_FONT = setup_chinese_font()

# ============ 2. Kivy 组件导入 ============
from kivy.app import App
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.label import Label
from kivy.uix.textinput import TextInput
from kivy.uix.modalview import ModalView
from kivy.uix.widget import Widget
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.dropdown import DropDown
from kivy.uix.spinner import Spinner, SpinnerOption
from kivy.animation import Animation
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics import (
    Color,
    InstructionGroup,
    Line,
    PopMatrix,
    PushMatrix,
    Rectangle,
    RoundedRectangle,
    Scale,
    Translate,
)
from kivy.properties import ListProperty, NumericProperty, StringProperty


# ============ 3. UI 主题与路径工具 ============

def _rgb(hex_value, alpha=1.0):
    hex_value = hex_value.lstrip('#')
    return tuple(int(hex_value[i:i + 2], 16) / 255.0 for i in (0, 2, 4)) + (alpha,)


# 米色纸张 + 墨色主按钮 + 古铜色点缀：跟认可的网页预览同一套颜色。
PAGE_BG = _rgb('#F1EADD')
PAGE_TOP = _rgb('#F3EDE1')
PAGE_BOTTOM = _rgb('#EDE5D6')
SURFACE_BG = _rgb('#FBF8F2')
FILL_COLOR = _rgb('#F3EDE2')
FILL_PRESSED = _rgb('#E8DFD0')
TEXT_COLOR = _rgb('#2A2724')
INK_SOFT = _rgb('#5A534B')
MUTED_COLOR = _rgb('#938A7C')
HAIRLINE_COLOR = _rgb('#E3D9C8')
INK_COLOR = _rgb('#2A2724')
INK_PRESSED = _rgb('#45403A')
ACCENT_COLOR = _rgb('#A8763C')
ACCENT_SOFT = _rgb('#C9A06A')
SUCCESS_COLOR = _rgb('#4E7A54')
DANGER_COLOR = _rgb('#B5543F')
WHITE = (1, 1, 1, 1)

# 旧名称保留，方便其他代码继续引用
PRIMARY_COLOR = INK_COLOR
BORDER_COLOR = HAIRLINE_COLOR

CARD_RADIUS = dp(22)
CONTROL_RADIUS = dp(12)
COLUMN_MAX_WIDTH = dp(600)


def _mix(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(4))


class Spring:
    """阻尼弹簧，用来做 iOS 那种按下收缩、松手带一点过冲的回弹。"""

    _STEP = 1 / 240.0

    def __init__(self, value, on_update):
        self.value = value
        self.target = value
        self.velocity = 0.0
        self.stiffness = 300.0
        self.damping = 20.0
        self._on_update = on_update
        self._event = None

    def to(self, target, stiffness, damping):
        self.target = target
        self.stiffness = stiffness
        self.damping = damping
        if self._event is None:
            self._event = Clock.schedule_interval(self._tick, 0)

    def jump(self, value):
        self.value = self.target = value
        self.velocity = 0.0
        self._on_update(value)

    def _tick(self, dt):
        dt = min(dt, 1 / 30.0)
        steps = max(1, int(round(dt / self._STEP)))
        h = dt / steps
        for _ in range(steps):
            force = -self.stiffness * (self.value - self.target) - self.damping * self.velocity
            self.velocity += force * h
            self.value += self.velocity * h
        settled = abs(self.value - self.target) < 1e-4 and abs(self.velocity) < 1e-3
        if settled:
            self.value = self.target
            self.velocity = 0.0
        self._on_update(self.value)
        if settled:
            self._event = None
            return False
        return True


class SoftShadow:
    """用几层很淡的圆角矩形叠出柔和投影。

    不依赖特定的 GPU 着色器，Windows 和安卓上的表现一致。
    """

    def __init__(self, radius, layers=8, spread=dp(1.3), alpha=0.011,
                 offset=dp(2), tint=(0.25, 0.18, 0.08)):
        self.instructions = []
        self._rects = []
        for step in range(layers, 0, -1):
            grow = step * spread
            rect = RoundedRectangle(radius=[radius + grow])
            self.instructions += [Color(*tint, alpha), rect]
            self._rects.append((grow, rect))
        self._offset = offset

    def sync(self, pos, size):
        x, y = pos
        width, height = size
        for grow, rect in self._rects:
            rect.pos = (x - grow, y - grow - self._offset)
            rect.size = (width + grow * 2, height + grow * 2)


def _install_layer(widget, *instructions, index=0):
    """把背景指令打包成一组，插到 canvas.before 的最前面，保证画在控件自身内容之下。

    直接逐条 insert 的指令在部分 Kivy 版本里不会被绘制，打包成 InstructionGroup 才可靠。
    """
    group = InstructionGroup()
    for instruction in instructions:
        group.add(instruction)
    widget.canvas.before.insert(index, group)
    return group


class SpringPressMixin:
    """给按钮加按压手感：按下缩到 0.95，松手弹回并轻微过冲。"""

    press_scale = NumericProperty(0.95)
    press_amount = NumericProperty(0.0)

    def _setup_spring_surface(self, fill, radius, shadow=False):
        self._scale = Scale(x=1, y=1, z=1, origin=(0, 0))
        layer = [PushMatrix(), self._scale]
        self._shadow = None
        if shadow:
            self._shadow = SoftShadow(radius, layers=6, spread=dp(1.2), alpha=0.03,
                                      offset=dp(3), tint=(0.10, 0.08, 0.06))
            layer += self._shadow.instructions
        self._fill_color = Color(*fill)
        self._fill_rect = RoundedRectangle(radius=[radius])
        layer += [self._fill_color, self._fill_rect]
        _install_layer(self, *layer)
        self.canvas.after.add(PopMatrix())

        self._spring = Spring(1.0, self._apply_scale)
        self.bind(pos=self._sync_spring_surface, size=self._sync_spring_surface)
        self.bind(state=self._on_spring_state, disabled=self._on_spring_disabled)
        self._sync_spring_surface()

    def _sync_spring_surface(self, *_):
        self._scale.origin = (self.center_x, self.center_y)
        self._fill_rect.pos = self.pos
        self._fill_rect.size = self.size
        if self._shadow is not None:
            self._shadow.sync(self.pos, self.size)

    def _apply_scale(self, value):
        self._scale.x = value
        self._scale.y = value

    def _on_spring_state(self, _instance, state):
        Animation.cancel_all(self, 'press_amount')
        if state == 'down':
            self._spring.to(self.press_scale, stiffness=900.0, damping=52.0)
            Animation(press_amount=1.0, d=0.08, t='out_quad').start(self)
        else:
            # 欠阻尼：回到 1.0 时会冲过一点点再落回，这就是“弹”的来源
            self._spring.to(1.0, stiffness=320.0, damping=15.0)
            Animation(press_amount=0.0, d=0.28, t='out_quad').start(self)

    def _on_spring_disabled(self, _instance, disabled):
        Animation.cancel_all(self, 'opacity')
        Animation(opacity=0.42 if disabled else 1.0, d=0.18, t='out_quad').start(self)


BUTTON_STYLES = {
    # variant: (底色, 按下底色, 文字色, 是否带阴影)
    'primary': (INK_COLOR, INK_PRESSED, WHITE, True),
    'secondary': (FILL_COLOR, FILL_PRESSED, TEXT_COLOR, False),
    'ghost': ((1, 1, 1, 0), _rgb('#000000', 0.05), ACCENT_COLOR, False),
    'row': ((1, 1, 1, 0), _rgb('#000000', 0.045), TEXT_COLOR, False),
}


class SpringButton(SpringPressMixin, ButtonBehavior, Label):
    """圆角按钮，带 iOS 式弹性按压。"""

    def __init__(self, variant='secondary', radius=None, **kwargs):
        fill, pressed, fg, shadow = BUTTON_STYLES[variant]
        self._fill_normal = fill
        self._fill_down = pressed
        kwargs.setdefault('color', fg)
        kwargs.setdefault('font_size', sp(14))
        kwargs.setdefault('bold', variant == 'primary')
        kwargs.setdefault('halign', 'center')
        kwargs.setdefault('valign', 'middle')
        if variant == 'row':
            kwargs.setdefault('press_scale', 0.98)
            kwargs['halign'] = 'left'
        super().__init__(**kwargs)
        self._variant = variant
        self._setup_spring_surface(
            fill,
            CONTROL_RADIUS if radius is None else radius,
            shadow=shadow,
        )
        self.bind(press_amount=self._sync_fill, size=self._sync_text_size)
        self._sync_text_size()

    def _sync_fill(self, *_):
        self._fill_color.rgba = _mix(self._fill_normal, self._fill_down, self.press_amount)

    def _sync_text_size(self, *_):
        inset = dp(14) if self._variant == 'row' else dp(8)
        self.text_size = (max(0, self.width - inset * 2), None)


class SoftDropDown(DropDown):
    """下拉菜单：白色圆角卡片 + 柔和阴影，展开时淡入。"""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._shadow = SoftShadow(CONTROL_RADIUS, layers=7, spread=dp(1.8),
                                  alpha=0.025, offset=dp(4))
        layer = list(self._shadow.instructions)
        self._bg = RoundedRectangle(radius=[CONTROL_RADIUS])
        layer += [Color(*SURFACE_BG), self._bg]
        _install_layer(self, *layer)
        self.bind(pos=self._sync_bg, size=self._sync_bg)

    def _sync_bg(self, *_):
        self._bg.pos = self.pos
        self._bg.size = self.size
        self._shadow.sync(self.pos, self.size)

    def open(self, widget):
        super().open(widget)
        self.opacity = 0
        Animation(opacity=1, d=0.16, t='out_quad').start(self)


class SoftSpinnerOption(SpinnerOption):
    def __init__(self, **kwargs):
        kwargs.update(
            background_normal='',
            background_down='',
            background_color=(0, 0, 0, 0),
            color=TEXT_COLOR,
            font_size=sp(14),
            height=dp(44),
        )
        super().__init__(**kwargs)
        self._tint = Color(0, 0, 0, 0)
        self._tint_rect = RoundedRectangle(radius=[dp(8)])
        _install_layer(self, self._tint, self._tint_rect)
        self.bind(pos=self._sync, size=self._sync, state=self._sync)

    def _sync(self, *_):
        inset = dp(4)
        self._tint_rect.pos = (self.x + inset, self.y + dp(2))
        self._tint_rect.size = (self.width - inset * 2, self.height - dp(4))
        self._tint.a = 0.05 if self.state == 'down' else 0


class SoftSpinner(SpringPressMixin, Spinner):
    """编码选择：浅色圆角底 + 右侧细箭头，按下同样有回弹。"""

    def __init__(self, **kwargs):
        kwargs.update(
            background_normal='',
            background_down='',
            background_color=(0, 0, 0, 0),
            option_cls=SoftSpinnerOption,
            dropdown_cls=SoftDropDown,
        )
        kwargs.setdefault('color', TEXT_COLOR)
        kwargs.setdefault('font_size', sp(14))
        kwargs.setdefault('halign', 'left')
        kwargs.setdefault('valign', 'middle')
        kwargs.setdefault('press_scale', 0.97)
        super().__init__(**kwargs)
        self._setup_spring_surface(FILL_COLOR, CONTROL_RADIUS)
        self._chevron_color = Color(*MUTED_COLOR)
        self._chevron = Line(width=dp(1.2), cap='round', joint='round')
        self.canvas.before.add(self._chevron_color)
        self.canvas.before.add(self._chevron)
        self.bind(pos=self._sync_chevron, size=self._sync_chevron, press_amount=self._sync_press)
        self._sync_chevron()

    def _sync_press(self, *_):
        self._fill_color.rgba = _mix(FILL_COLOR, FILL_PRESSED, self.press_amount)

    def _sync_chevron(self, *_):
        self.text_size = (max(0, self.width - dp(28)), None)
        cx = self.right - dp(18)
        cy = self.center_y
        w, h = dp(4.5), dp(2.6)
        self._chevron.points = [cx - w, cy + h, cx, cy - h, cx + w, cy + h]


class SoftInput(TextInput):
    """浅底圆角输入框；获得焦点时变白并出现古铜色细边。"""

    focus_amount = NumericProperty(0.0)

    def __init__(self, **kwargs):
        defaults = dict(
            multiline=False,
            font_size=sp(14),
            foreground_color=TEXT_COLOR,
            hint_text_color=_rgb('#938A7C', 0.85),
            cursor_color=ACCENT_COLOR,
            cursor_width=dp(1.6),
            selection_color=_rgb('#A8763C', 0.25),
            background_normal='',
            background_active='',
            background_disabled_normal='',
            background_color=(0, 0, 0, 0),
            padding=[dp(12), dp(10)],
            write_tab=False,
        )
        defaults.update(kwargs)
        super().__init__(**defaults)
        self._radius = dp(11)
        self._fill_color = Color(*FILL_COLOR)
        self._fill = RoundedRectangle(radius=[self._radius])
        self._ring_color = Color(*ACCENT_COLOR[:3], 0)
        self._ring = Line(width=dp(1.1))
        _install_layer(self, self._fill_color, self._fill, self._ring_color, self._ring)
        self.bind(pos=self._sync_bg, size=self._sync_bg)
        self.bind(focus=self._on_focus_anim, focus_amount=self._sync_focus)
        self._sync_bg()

    def _sync_bg(self, *_):
        self._fill.pos = self.pos
        self._fill.size = self.size
        self._ring.rounded_rectangle = (
            self.x, self.y, self.width, self.height, self._radius
        )

    def _on_focus_anim(self, _instance, focused):
        Animation.cancel_all(self, 'focus_amount')
        Animation(focus_amount=1.0 if focused else 0.0, d=0.2, t='out_quad').start(self)

    def _sync_focus(self, *_):
        self._fill_color.rgba = _mix(FILL_COLOR, SURFACE_BG, self.focus_amount)
        self._ring_color.a = 0.85 * self.focus_amount


class SoftProgressBar(Widget):
    """细圆角进度条，数值变化时平滑过渡，完成后转为柔和的绿色。"""

    value = NumericProperty(0.0)
    max = NumericProperty(1.0)
    shown = NumericProperty(0.0)
    fill_color = ListProperty(list(ACCENT_COLOR))

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        with self.canvas:
            Color(*FILL_COLOR)
            self._track = RoundedRectangle()
            self._fill_instr = Color(*ACCENT_COLOR)
            self._bar = RoundedRectangle()
        self.bind(pos=self._redraw, size=self._redraw, shown=self._redraw, max=self._redraw)
        self.bind(value=self._on_value, fill_color=self._on_fill_color)
        self._redraw()

    def _on_value(self, *_):
        Animation.cancel_all(self, 'shown')
        if self.value <= 0:
            self.shown = 0
        else:
            Animation(shown=self.value, d=0.45, t='out_cubic').start(self)
        done = self.max > 0 and self.value >= self.max
        target = SUCCESS_COLOR if done else ACCENT_COLOR
        Animation.cancel_all(self, 'fill_color')
        Animation(fill_color=list(target), d=0.35).start(self)

    def _on_fill_color(self, *_):
        self._fill_instr.rgba = self.fill_color

    def _redraw(self, *_):
        radius = self.height / 2.0
        self._track.pos = self.pos
        self._track.size = self.size
        self._track.radius = [radius]
        fraction = 0.0 if self.max <= 0 else max(0.0, min(1.0, self.shown / self.max))
        width = self.width * fraction
        if 0 < width < self.height:
            width = self.height
        self._bar.pos = self.pos
        self._bar.size = (width, self.height)
        self._bar.radius = [radius]


class RevealMixin:
    """出场动画：从下方轻轻浮起并淡入。"""

    def _setup_reveal(self):
        self._offset = Translate(0, 0)
        _install_layer(self, PushMatrix(), self._offset)
        self.canvas.after.add(PopMatrix())
        self._reveal_spring = Spring(0.0, self._apply_offset)

    def _apply_offset(self, value):
        self._offset.y = value

    def reveal(self, delay=0.0):
        self.opacity = 0
        self._reveal_spring.jump(-dp(18))

        def start(_dt):
            Animation(opacity=1, d=0.35, t='out_quad').start(self)
            self._reveal_spring.to(0.0, stiffness=170.0, damping=22.0)

        Clock.schedule_once(start, delay)


class Card(RevealMixin, BoxLayout):
    """白色圆角卡片，带很淡的投影。fit=True 时高度跟随内容。"""

    def __init__(self, fit=True, radius=CARD_RADIUS, **kwargs):
        kwargs.setdefault('orientation', 'vertical')
        kwargs.setdefault('padding', [dp(16), dp(6)])
        if fit:
            kwargs.setdefault('size_hint_y', None)
        super().__init__(**kwargs)
        if fit:
            self.bind(minimum_height=self.setter('height'))
        self._setup_reveal()
        self._shadow = SoftShadow(radius)
        self._surface = RoundedRectangle(radius=[radius])
        self._border = Line(width=1)
        layer = self._shadow.instructions + [
            Color(*SURFACE_BG), self._surface, Color(*HAIRLINE_COLOR), self._border
        ]
        self._radius = radius
        # 放在位移指令之后，让卡片和里面的内容一起浮起
        _install_layer(self, *layer, index=1)
        self.bind(pos=self._sync_surface, size=self._sync_surface)

    def _sync_surface(self, *_):
        self._surface.pos = self.pos
        self._surface.size = self.size
        self._border.rounded_rectangle = (
            self.x, self.y, self.width, self.height, self._radius
        )
        self._shadow.sync(self.pos, self.size)



class RevealBox(RevealMixin, BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._setup_reveal()


class Hairline(Widget):
    """行与行之间 1 像素的分隔线，左侧缩进与输入框对齐。"""

    def __init__(self, inset=0, **kwargs):
        kwargs.setdefault('size_hint_y', None)
        kwargs.setdefault('height', 1)
        super().__init__(**kwargs)
        self._inset = inset
        with self.canvas:
            Color(*HAIRLINE_COLOR)
            self._rect = Rectangle()
        self.bind(pos=self._sync, size=self._sync)

    def _sync(self, *_):
        self._rect.pos = (self.x + self._inset, self.y)
        self._rect.size = (max(0, self.width - self._inset), 1)


class ReadingPane(ScrollView):
    """只读长文：把文字切成几段 Label 放进 ScrollView。

    以前正文和日志用只读 TextInput，安卓上一长按或双击就弹出「Select All」，
    手指一拖又变成选字，没法往下滑。Label 不能选字，滑动全交给 ScrollView。
    分段是因为一个 Label 就是一张贴图，整章塞进一张会超过手机显卡的尺寸上限。
    """

    text = StringProperty('')
    CHUNK_CHARS = 400

    def __init__(self, text='', font_size=None, color=TEXT_COLOR, line_height=1.45,
                 padding=(0, 0), font_name=None, fill=False, stick_to_end=False, **kwargs):
        kwargs.setdefault('do_scroll_x', False)
        kwargs.setdefault('bar_width', dp(3))
        kwargs.setdefault('bar_color', _rgb('#A8763C', 0.45))
        kwargs.setdefault('bar_inactive_color', _rgb('#A8763C', 0.15))
        super().__init__(**kwargs)
        self._label_style = dict(
            font_size=font_size or sp(14),
            color=color,
            line_height=line_height,
            halign='left',
            valign='top',
        )
        if font_name:
            self._label_style['font_name'] = font_name
        self._stick_to_end = stick_to_end
        self._column = BoxLayout(orientation='vertical', size_hint_y=None,
                                 padding=[padding[0], padding[1]], spacing=0)
        self._column.bind(minimum_height=self._column.setter('height'))
        self._column.bind(height=self._keep_end)
        self.add_widget(self._column)
        if fill:
            with self.canvas.before:
                Color(*FILL_COLOR)
                self._fill = RoundedRectangle(radius=[dp(11)])
            self.bind(pos=self._sync_fill, size=self._sync_fill)
        self.bind(text=self._rebuild)
        self.text = text

    def _sync_fill(self, *_):
        self._fill.pos = self.pos
        self._fill.size = self.size

    @classmethod
    def split_chunks(cls, text):
        """按行把文字拼成不超过 CHUNK_CHARS 字的块；单行太长就硬切开。"""
        chunks, current = [], ''
        for line in text.split('\n'):
            while len(line) > cls.CHUNK_CHARS:
                if current:
                    chunks.append(current)
                    current = ''
                cut = cls._cut_point(line)
                chunks.append(line[:cut])
                line = line[cut:]
            if current and len(current) + 1 + len(line) > cls.CHUNK_CHARS:
                chunks.append(current)
                current = line
            else:
                current = line if not current else current + '\n' + line
        if current:
            chunks.append(current)
        return chunks

    @classmethod
    def _cut_point(cls, line):
        # 尽量切在句号、问号这类标点后面，读起来不突兀
        window = line[:cls.CHUNK_CHARS]
        best = max(window.rfind(mark) for mark in '。！？；…」”.!?;')
        return best + 1 if best >= cls.CHUNK_CHARS // 2 else cls.CHUNK_CHARS

    def _rebuild(self, *_):
        self._column.clear_widgets()
        for chunk in self.split_chunks(self.text):
            label = Label(text=chunk, size_hint_y=None, **self._label_style)
            label.bind(width=lambda lbl, w: setattr(lbl, 'text_size', (w, None)),
                       texture_size=lambda lbl, size: setattr(lbl, 'height', size[1]))
            self._column.add_widget(label)
        self.scroll_y = 0 if self._stick_to_end else 1

    def _keep_end(self, *_):
        if self._stick_to_end:
            self.scroll_y = 0

    def on_touch_down(self, touch):
        # 用户自己动手滑了，就不再自动跳到底部
        if self.collide_point(*touch.pos):
            self._stick_to_end = False
        return super().on_touch_down(touch)


def make_label(text, color=TEXT_COLOR, size=14, bold=False, height=None,
               halign='left', wrap=False, **kwargs):
    """左对齐标签：单行超长时从中间省略，wrap=True 时自动换行。"""
    label = Label(
        text=text,
        color=color,
        font_size=sp(size),
        bold=bold,
        halign=halign,
        valign='middle',
        **kwargs
    )
    if height is not None:
        label.size_hint_y = None
        label.height = height
    if wrap:
        label.bind(width=lambda obj, width: setattr(obj, 'text_size', (width, None)))
    else:
        label.shorten = True
        label.shorten_from = 'center'
        label.bind(size=lambda obj, size: setattr(obj, 'text_size', size))
    return label


def section_label(text):
    """卡片上方的小标题，像 iOS 设置页的分组名。"""
    box = BoxLayout(size_hint_y=None, height=dp(34), padding=[dp(6), 0, 0, dp(6)])
    label = Label(text=text, color=MUTED_COLOR, font_size=sp(12.5),
                  halign='left', valign='bottom')
    label.bind(size=lambda obj, size: setattr(obj, 'text_size', size))
    box.add_widget(label)
    return box


class Sheet(ModalView):
    """圆角浮层，替代默认的深色 Popup；打开时卡片从下方弹入。"""

    def __init__(self, title='', **kwargs):
        kwargs.setdefault('size_hint', (0.94, 0.9))
        kwargs.setdefault('background', '')
        kwargs.setdefault('background_color', (0, 0, 0, 0))
        kwargs.setdefault('overlay_color', (0.10, 0.08, 0.05, 0.32))
        super().__init__(**kwargs)
        self.card = Card(fit=False, radius=dp(22), padding=[dp(18), dp(16)], spacing=dp(10))
        self.title_label = make_label(title, TEXT_COLOR, 17, bold=True, height=dp(30))
        self.card.add_widget(self.title_label)
        self.add_widget(self.card)

    @property
    def title(self):
        return self.title_label.text

    @title.setter
    def title(self, value):
        self.title_label.text = value

    def open(self, *args, **kwargs):
        super().open(*args, **kwargs)
        self.card.reveal(0.0)


def get_windows_drives():
    """返回 Windows 当前可用磁盘根目录，例如 C:\\、D:\\、E:\\。"""
    if platform != 'win':
        return []
    try:
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        return [
            f'{chr(65 + index)}:\\'
            for index in range(26)
            if mask & (1 << index)
        ]
    except Exception:
        return []


# ============ 3. 平台无关转换核心 ============

from core import (
    Chapter,
    ConvertOptions,
    analyze_txt,
    convert_txt_to_epub,
    extract_metadata,
    validate_epub,
)

# ============ 6. Kivy UI 界面层 ============

PREVIEW_CHAR_LIMIT = 20000


def preview_text(lines, indent=''):
    """正文预览最多显示前 2 万字：整本书没分章时，一章就是整本书，全塞进输入框会卡住。"""
    paragraphs = [line.strip() for line in lines if line.strip()]
    text = '\n'.join(indent + line for line in paragraphs)
    if len(text) > PREVIEW_CHAR_LIMIT:
        text = text[:PREVIEW_CHAR_LIMIT] + '\n\n（预览只显示前 2 万字，转换时会保留全文）'
    return text


class ChapterPreviewModal(Sheet):
    """章节目录和正文预览弹窗。"""

    def __init__(self, parse_result: Dict, **kwargs):
        super().__init__(**kwargs)
        self.title = f"章节预览 · 共 {len(parse_result['chapters'])} 章"
        layout = self.card

        stat_lbl = make_label(
            f"{parse_result['title']}  ·  {parse_result['author']}  ·  "
            f"{parse_result['encoding']}  ·  {parse_result['total_words']} 字",
            MUTED_COLOR, 12.5, height=dp(22)
        )
        layout.add_widget(stat_lbl)

        # 目录放在一块浅色内嵌底板上
        list_box = BoxLayout(padding=[dp(4), dp(4)], size_hint_y=None, height=dp(190))
        with list_box.canvas.before:
            Color(*FILL_COLOR)
            list_bg = RoundedRectangle(radius=[CONTROL_RADIUS])
        list_box.bind(
            pos=lambda obj, value: setattr(list_bg, 'pos', value),
            size=lambda obj, value: setattr(list_bg, 'size', value),
        )
        chapter_scroll = ScrollView(bar_width=dp(3), bar_color=(0, 0, 0, 0.2),
                                    bar_inactive_color=(0, 0, 0, 0.06))
        grid = GridLayout(cols=1, spacing=0, size_hint_y=None)
        grid.bind(minimum_height=grid.setter('height'))

        for ch in parse_result['chapters']:
            words = sum(len(line) for line in ch.content)
            button = SpringButton(
                variant='row',
                text=(
                    f"[color=938A7C]{ch.index:03d}[/color]   {escape_markup(ch.title)}"
                    f"   [color=938A7C][size={int(sp(11.5))}]{words} 字[/size][/color]"
                ),
                markup=True,
                shorten=True,
                shorten_from='right',
                size_hint_y=None,
                height=dp(40),
                radius=dp(10),
            )
            button.bind(
                on_release=lambda instance, chapter=ch: self._show_chapter(chapter)
            )
            grid.add_widget(button)

        chapter_scroll.add_widget(grid)
        list_box.add_widget(chapter_scroll)
        layout.add_widget(list_box)

        self.content_title = make_label('正文预览', TEXT_COLOR, 15, bold=True, height=dp(30))
        layout.add_widget(self.content_title)

        self.content_view = ReadingPane(
            text='请点击上方章节查看具体正文内容',
            font_size=sp(14),
            line_height=1.35,
            padding=(dp(14), dp(12)),
            fill=True,
        )
        layout.add_widget(self.content_view)

        close_btn = SpringButton(
            variant='primary',
            text='关闭预览',
            size_hint_y=None,
            height=dp(48),
        )
        close_btn.bind(on_release=self.dismiss)
        layout.add_widget(close_btn)

        if parse_result['chapters']:
            self._show_chapter(parse_result['chapters'][0])

    def _show_chapter(self, chapter: Chapter):
        self.content_title.text = f"{chapter.title}  ·  {sum(len(line) for line in chapter.content)} 字"
        self.content_view.text = preview_text(chapter.content) or '（本章暂无正文）'
        self.content_view.cursor = (0, 0)
        self.content_view.scroll_y = 1


class CustomFileChooserPopup(Sheet):
    """桌面端文件选择器：支持磁盘、常用目录、路径输入和明亮主题。"""

    def __init__(self, title_text: str, filters: List[str], on_select_callback, **kwargs):
        super().__init__(title=title_text, **kwargs)
        self.on_select_callback = on_select_callback
        self.selected_file = None

        self._allowed_suffixes = tuple(
            pattern[1:].lower()
            for pattern in filters
            if isinstance(pattern, str) and pattern.startswith('*.')
        )

        if platform == 'android':
            init_path = '/storage/emulated/0/Download'
            if not os.path.exists(init_path):
                init_path = '/storage/emulated/0'
        else:
            init_path = str(Path.home())

        from kivy.uix.filechooser import FileChooserListView

        main_layout = self.card

        # 桌面端显示磁盘和常用目录；Android 端由系统 ACTION_OPEN_DOCUMENT 处理。
        nav_scroll = ScrollView(
            size_hint_y=None,
            height=dp(40),
            do_scroll_y=False,
            bar_width=0
        )
        nav_layout = BoxLayout(
            orientation='horizontal',
            size_hint_x=None,
            spacing=dp(6)
        )
        nav_layout.bind(minimum_width=nav_layout.setter('width'))

        def add_nav_button(label, target):
            if target and os.path.isdir(target):
                btn = SpringButton(
                    variant='secondary',
                    text=label,
                    size_hint_x=None,
                    width=dp(88),
                    font_size=sp(13),
                    radius=dp(20),
                )
                btn.bind(on_release=lambda *_: self._goto_dir(target))
                nav_layout.add_widget(btn)

        if platform == 'win':
            for drive in get_windows_drives():
                add_nav_button(f'磁盘 {drive[0]}:', drive)
            add_nav_button('桌面', str(Path.home() / 'Desktop'))
            add_nav_button('文档', str(Path.home() / 'Documents'))
            add_nav_button('下载', str(Path.home() / 'Downloads'))
        elif platform != 'android':
            add_nav_button('用户目录', str(Path.home()))
            add_nav_button('桌面', str(Path.home() / 'Desktop'))
            add_nav_button('文档', str(Path.home() / 'Documents'))
            add_nav_button('下载', str(Path.home() / 'Downloads'))

        if nav_layout.children:
            nav_scroll.add_widget(nav_layout)
            main_layout.add_widget(nav_scroll)

        path_row = BoxLayout(size_hint_y=None, height=dp(42), spacing=dp(8))
        self.path_input = SoftInput(
            text=init_path,
            font_size=sp(13),
            hint_text='输入任意文件夹路径',
        )
        path_row.add_widget(self.path_input)
        go_btn = SpringButton(
            variant='secondary',
            text='前往',
            size_hint_x=None,
            width=dp(72),
            font_size=sp(13),
        )
        go_btn.bind(on_release=lambda *_: self._goto_from_input())
        path_row.add_widget(go_btn)
        main_layout.add_widget(path_row)

        # Kivy 自带的文件列表是浅色文字，放进一块深色内嵌区域里才看得清。
        well = BoxLayout(padding=[dp(6), dp(6)])
        with well.canvas.before:
            Color(*_rgb('#2A2926'))
            well_bg = RoundedRectangle(radius=[CONTROL_RADIUS])
        well.bind(
            pos=lambda obj, value: setattr(well_bg, 'pos', value),
            size=lambda obj, value: setattr(well_bg, 'size', value),
        )
        self.chooser = FileChooserListView(
            path=init_path if os.path.isdir(init_path) else str(Path.home()),
            filters=[self._filter_file] if self._allowed_suffixes else [],
            dirselect=False,
            multiselect=False,
            show_hidden=False
        )
        self.chooser.bind(selection=self._on_selection)
        self.chooser.bind(on_submit=self._on_submit)
        self.chooser.bind(path=self._on_path_changed)
        well.add_widget(self.chooser)
        main_layout.add_widget(well)

        self.selection_label = make_label('请选择一个文件', MUTED_COLOR, 12.5, height=dp(24))
        main_layout.add_widget(self.selection_label)

        btn_bar = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(10))
        cancel_btn = SpringButton(variant='secondary', text='取消')
        cancel_btn.bind(on_release=self.dismiss)
        confirm_btn = SpringButton(variant='primary', text='确认选择')
        confirm_btn.bind(on_release=self._on_confirm)
        btn_bar.add_widget(cancel_btn)
        btn_bar.add_widget(confirm_btn)
        main_layout.add_widget(btn_bar)

    def _filter_file(self, folder, filename):
        if not self._allowed_suffixes:
            return True
        return os.path.basename(filename).lower().endswith(self._allowed_suffixes)

    def _goto_dir(self, target):
        if os.path.isdir(target):
            self.chooser.path = target

    def _goto_from_input(self):
        target = os.path.expandvars(os.path.expanduser(self.path_input.text.strip()))
        if os.path.isdir(target):
            self.chooser.path = target
        else:
            self.selection_label.text = '路径不存在，请检查输入'

    def _on_path_changed(self, chooser, path):
        self.path_input.text = path

    def _on_selection(self, chooser, selection):
        self.selected_file = None
        if selection and os.path.isfile(selection[0]):
            self.selected_file = selection[0]
            self.selection_label.text = f'已选择：{Path(selection[0]).name}'

    def _on_submit(self, chooser, selection, touch):
        if selection and os.path.isfile(selection[0]):
            self.on_select_callback(selection[0])
            self.dismiss()

    def _on_confirm(self, instance):
        if self.selected_file and os.path.isfile(self.selected_file):
            self.on_select_callback(self.selected_file)
            self.dismiss()
        else:
            self.selection_label.text = '请先选择一个文件'


# ============ 叠放卡片界面组件 ============
# 对应网页预览里认可的设计：三张可以上下或左右滑动切换的叠放卡片、
# 底部页点、点章节弹出的底部浮层，以及完成后从底部浮起的提示条。

def _first_existing(paths):
    for path in paths:
        if path and os.path.exists(path):
            return path
    return None


# 衬线字体：Windows 用宋体 / Georgia，安卓和其他系统找不到时退回默认字体。
SERIF_FONT = _first_existing([
    'C:/Windows/Fonts/simsun.ttc',
    'C:/Windows/Fonts/STSONG.TTF',
    '/system/fonts/NotoSerifCJK-Regular.ttc',
    '/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc',
    '/System/Library/Fonts/Supplemental/Songti.ttc',
])
LATIN_SERIF_FONT = _first_existing([
    'C:/Windows/Fonts/georgia.ttf',
    '/system/fonts/NotoSerif-Regular.ttf',
    '/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf',
    '/System/Library/Fonts/Supplemental/Georgia.ttf',
]) or SERIF_FONT


def serif(label, latin=False):
    font = LATIN_SERIF_FONT if latin else SERIF_FONT
    if font:
        label.font_name = font
    return label


def _gradient_texture(top, bottom, steps=64):
    from kivy.graphics.texture import Texture
    buf = bytearray()
    for i in range(steps):
        t = i / (steps - 1)
        # 纹理第一行在底部
        c = _mix(bottom, top, t)
        buf += bytes(int(v * 255) for v in c)
    tex = Texture.create(size=(1, steps), colorfmt='rgba')
    tex.blit_buffer(bytes(buf), colorfmt='rgba', bufferfmt='ubyte')
    return tex


def _glow_texture(color, size=64):
    from kivy.graphics.texture import Texture
    buf = bytearray()
    half = (size - 1) / 2.0
    for y in range(size):
        for x in range(size):
            d = (((x - half) / half) ** 2 + ((y - half) / half) ** 2) ** 0.5
            a = max(0.0, 1.0 - d) ** 2
            buf += bytes((int(color[0] * 255), int(color[1] * 255),
                          int(color[2] * 255), int(a * 255)))
    tex = Texture.create(size=(size, size), colorfmt='rgba')
    tex.blit_buffer(bytes(buf), colorfmt='rgba', bufferfmt='ubyte')
    return tex


class BrandMark(Widget):
    """深色圆角方块里一本打开的书，线条用古铜色。"""

    def __init__(self, **kwargs):
        kwargs.setdefault('size_hint', (None, None))
        kwargs.setdefault('size', (dp(44), dp(44)))
        super().__init__(**kwargs)
        with self.canvas:
            Color(*INK_COLOR)
            self._bg = RoundedRectangle(radius=[dp(12)])
            Color(*ACCENT_SOFT)
            self._left = Line(width=dp(1.3), joint='round', cap='round')
            self._right = Line(width=dp(1.3), joint='round', cap='round')
            self._spine = Line(width=dp(1.3), cap='round')
        self.bind(pos=self._sync, size=self._sync)

    def _sync(self, *_):
        self._bg.pos = self.pos
        self._bg.size = self.size
        cx, cy = self.center
        w, h = dp(11), dp(8)
        self._left.points = [cx, cy - h + dp(1), cx - w, cy - h + dp(3),
                             cx - w, cy + h - dp(1), cx, cy + h - dp(3), cx, cy - h + dp(1)]
        self._right.points = [cx, cy - h + dp(1), cx + w, cy - h + dp(3),
                              cx + w, cy + h - dp(1), cx, cy + h - dp(3)]
        self._spine.points = [cx, cy - h + dp(1), cx, cy + h - dp(3)]


class DeckCard(Card):
    """叠放卡片里的一张：带标题、01 / 03 计数和自己的位移缩放。"""

    def __init__(self, title, number, total, **kwargs):
        kwargs.setdefault('padding', [dp(18), dp(14), dp(18), dp(16)])
        kwargs.setdefault('spacing', dp(10))
        super().__init__(fit=False, **kwargs)
        self._deck_t = Translate(0, 0)
        self._deck_s = Scale(1, 1, 1)
        _install_layer(self, PushMatrix(), self._deck_t, self._deck_s, index=0)
        self.canvas.after.add(PopMatrix())
        header = BoxLayout(size_hint_y=None, height=dp(26))
        header.add_widget(make_label(title, MUTED_COLOR, 12.5, bold=True))
        counter = make_label(f'{number:02d} / {total:02d}', ACCENT_COLOR, 13,
                             halign='right')
        counter.size_hint_x = None
        counter.width = dp(70)
        header.add_widget(serif(counter, latin=True))
        self.add_widget(header)

    def place(self, translate_y, scale, opacity):
        self._deck_t.y = translate_y
        self._deck_s.x = self._deck_s.y = scale
        self._deck_s.origin = (self.center_x, self.y)
        self.opacity = opacity


class StackDeck(RevealMixin, Widget):
    """几张卡片叠在一起，可以上下或左右滑动切换（像 iPhone 的叠放小组件）。"""

    position = NumericProperty(0.0)   # 当前位置，可以是小数（拖动中）
    index = NumericProperty(0)        # 停下来的那一张

    PEEK = dp(14)          # 后面每张卡露出的高度
    SHRINK = 0.055         # 后面每张卡缩小的比例
    TRAVEL = dp(360)       # 拖动多远算一整张
    THRESHOLD = dp(72)     # 松手时超过这个距离就翻页

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.cards = []
        self._spring = Spring(0.0, self._on_spring)
        self._drag = None
        self._last_wheel = 0.0
        self._setup_reveal()
        self.bind(pos=self._layout, size=self._layout, position=self._render)

    def add_card(self, card):
        self.cards.append(card)

    def finish(self):
        # 序号小的卡在最上层：倒着加进去
        for card in reversed(self.cards):
            self.add_widget(card)
        self._layout()

    def _layout(self, *_):
        room = self.PEEK * 2
        for card in self.cards:
            card.pos = (self.x, self.y + room)
            card.size = (self.width, max(0, self.height - room))
        self._render()

    def _on_spring(self, value):
        self.position = value

    def _render(self, *_):
        for i, card in enumerate(self.cards):
            r = i - self.position
            if r >= 0:
                opacity = 1.0 if r <= 2.2 else max(0.0, 1.0 - (r - 2.2) * 1.5)
                card.place(-self.PEEK * r, 1.0 - self.SHRINK * r, opacity)
            else:
                card.place(self.TRAVEL * -r, 1.0, max(0.0, 1.0 + r * 2.2))

    def go(self, target, animate=True):
        target = max(0, min(len(self.cards) - 1, int(target)))
        self.index = target
        if animate:
            # 欠阻尼弹簧：停下前会轻微冲过一点
            self._spring.value = self.position
            self._spring.to(float(target), stiffness=210.0, damping=21.0)
        else:
            self._spring.jump(float(target))

    def active_card(self):
        return self.cards[self.index] if self.cards else None

    # ---- 触摸 ----
    def on_touch_down(self, touch):
        if not self.collide_point(*touch.pos) or not self.cards:
            return False
        if getattr(touch, 'is_mouse_scrolling', False):
            now = Clock.get_time()
            if now - self._last_wheel > 0.35:
                self._last_wheel = now
                if touch.button in ('scrollup', 'scrollright'):
                    self.go(self.index + 1)
                else:
                    self.go(self.index - 1)
            return True
        touch.grab(self)
        touch.ud['stack_deck'] = {'start': touch.pos, 'mode': None, 'base': self.index}
        self.active_card().dispatch('on_touch_down', touch)
        return True

    def on_touch_move(self, touch):
        info = touch.ud.get('stack_deck')
        if touch.grab_current is not self or info is None:
            card = self.active_card()
            return card.dispatch('on_touch_move', touch) if card else False
        dx = touch.x - info['start'][0]
        dy = touch.y - info['start'][1]
        if info['mode'] is None and max(abs(dx), abs(dy)) > dp(12):
            info['mode'] = 'h' if abs(dx) > abs(dy) else 'v'
            self._release_children(touch)
        if info['mode'] is None:
            return False
        # 往上滑或往左滑都是下一张
        moved = dy if info['mode'] == 'v' else -dx
        info['moved'] = moved
        target = info['base'] + moved / self.TRAVEL
        last = len(self.cards) - 1
        if target < 0:
            target *= 0.3
        elif target > last:
            target = last + (target - last) * 0.3
        self._spring.jump(target)
        return True

    def on_touch_up(self, touch):
        info = touch.ud.get('stack_deck')
        if touch.grab_current is not self or info is None:
            card = self.active_card()
            return card.dispatch('on_touch_up', touch) if card else False
        touch.ungrab(self)
        if info['mode'] is None:
            return False
        moved = info.get('moved', 0.0)
        target = info['base']
        if moved > self.THRESHOLD:
            target += 1
        elif moved < -self.THRESHOLD:
            target -= 1
        self.go(target)
        return True

    @staticmethod
    def _release_children(touch):
        # 开始滑动后，按下的按钮不再触发，输入框也松开
        for ref in list(touch.grab_list):
            widget = ref() if callable(ref) else ref
            if widget is None or isinstance(widget, StackDeck):
                continue
            touch.ungrab(widget)
            if isinstance(widget, ButtonBehavior):
                widget.state = 'normal'
            if isinstance(widget, TextInput):
                widget.focus = False


class PageDots(Widget):
    """卡片下面的页点：当前页拉长成古铜色的小胶囊，点一下可以跳过去。"""

    def __init__(self, deck, **kwargs):
        kwargs.setdefault('size_hint_y', None)
        kwargs.setdefault('height', dp(22))
        super().__init__(**kwargs)
        self.deck = deck
        self._dots = []
        with self.canvas:
            for _ in deck.cards:
                color = Color(*HAIRLINE_COLOR)
                rect = RoundedRectangle(radius=[dp(3)])
                self._dots.append((color, rect))
        self.bind(pos=self._redraw, size=self._redraw)
        deck.bind(position=self._redraw)
        self._redraw()

    def _geometry(self):
        n = len(self._dots)
        dot, gap, wide = dp(6), dp(8), dp(18)
        total = dot * (n - 1) + wide + gap * (n - 1)
        return dot, gap, wide, self.center_x - total / 2.0

    def _redraw(self, *_):
        dot, gap, wide, x = self._geometry()
        pos = self.deck.position
        for i, (color, rect) in enumerate(self._dots):
            near = max(0.0, 1.0 - abs(pos - i))
            width = dot + (wide - dot) * near
            rect.pos = (x, self.center_y - dot / 2.0)
            rect.size = (width, dot)
            color.rgba = _mix(_rgb('#D6CBB8'), ACCENT_COLOR, near)
            x += width + gap

    def on_touch_down(self, touch):
        if not self.collide_point(*touch.pos):
            return False
        for i, (_color, rect) in enumerate(self._dots):
            if rect.pos[0] - dp(6) <= touch.x <= rect.pos[0] + rect.size[0] + dp(6):
                self.deck.go(i)
                return True
        return True


class DropZone(SpringPressMixin, ButtonBehavior, BoxLayout):
    """虚线框：点一下选择 TXT，也可以把文件拖进窗口。选好后显示文件名。"""

    def __init__(self, **kwargs):
        kwargs.setdefault('orientation', 'vertical')
        kwargs.setdefault('padding', [dp(16), dp(14)])
        kwargs.setdefault('spacing', dp(4))
        kwargs.setdefault('press_scale', 0.97)
        super().__init__(**kwargs)
        self._fill_normal = FILL_COLOR
        self._fill_down = FILL_PRESSED
        self._setup_spring_surface(FILL_COLOR, dp(16))
        self.canvas.before.add(Color(*_rgb('#CDBFA6')))
        self._dash = Line(width=1, dash_length=dp(5), dash_offset=dp(4))
        self.canvas.before.add(self._dash)
        self.bind(pos=self._sync_dash, size=self._sync_dash,
                  press_amount=self._sync_fill)

        self.add_widget(Widget())
        self.icon = make_label('＋', ACCENT_COLOR, 22, halign='center', height=dp(30))
        self.add_widget(self.icon)
        self.title_label = make_label('点此选择 TXT 文件', TEXT_COLOR, 15, bold=True,
                                      halign='center', height=dp(24))
        self.add_widget(self.title_label)
        self.status_label = make_label(
            '或把文件拖进来' if platform == 'win' else '从设备里选一个 .txt 文件',
            MUTED_COLOR, 12.5, halign='center', height=dp(20)
        )
        self.add_widget(self.status_label)
        self.add_widget(Widget())
        self._dot = None

    def _sync_dash(self, *_):
        self._dash.rounded_rectangle = (self.x, self.y, self.width, self.height, dp(16))

    def _sync_fill(self, *_):
        self._fill_color.rgba = _mix(self._fill_normal, self._fill_down, self.press_amount)

    def show_file(self, name, size_text):
        self.icon.text = '●'
        self.icon.color = SUCCESS_COLOR
        self.icon.font_size = sp(12)
        self.title_label.text = f'{name}  ·  已载入'
        self.status_label.text = f'{size_text}  ·  点一下可以换一个'

    def reset(self):
        self.icon.text = '＋'
        self.icon.color = ACCENT_COLOR
        self.icon.font_size = sp(22)
        self.title_label.text = '点此选择 TXT 文件'
        self.status_label.text = (
            '或把文件拖进来' if platform == 'win' else '从设备里选一个 .txt 文件'
        )


def field_label(text):
    label = make_label(text, INK_SOFT, 12.5, height=dp(20))
    return label


class ChapterList(BoxLayout):
    """第三张卡里的章节列表：按卡片高度放得下几行就显示几行，最后一行是总数。"""

    def __init__(self, summary_button, on_pick, **kwargs):
        kwargs.setdefault('orientation', 'vertical')
        kwargs.setdefault('spacing', 0)
        super().__init__(**kwargs)
        self.summary_button = summary_button
        self.on_pick = on_pick
        self.chapters = []
        self.empty_label = make_label('选好 TXT 文件后，这里会列出识别到的章节',
                                      MUTED_COLOR, 13, halign='center', wrap=True)
        self.bind(height=self._rebuild)
        self._rebuild()

    @staticmethod
    def _place_chevron(chevron):
        def place(row, *_):
            x, cy = row.x + row.width - dp(16), row.y + row.height / 2.0
            chevron.points = [x - dp(4), cy + dp(5), x, cy, x - dp(4), cy - dp(5)]
        return place

    def set_chapters(self, chapters):
        self.chapters = list(chapters)
        self._rebuild()

    def _rebuild(self, *_):
        self.clear_widgets()
        row_h = dp(44)
        if not self.chapters:
            self.add_widget(self.empty_label)
            return
        slots = max(1, int(self.height // row_h) - 1)
        for ch in self.chapters[:slots]:
            row = SpringButton(
                variant='row',
                text=(
                    f"[color=A8763C]{ch.index:02d}[/color]    {escape_markup(ch.title)}"
                ),
                markup=True,
                shorten=True,
                shorten_from='right',
                size_hint_y=None,
                height=row_h,
                radius=dp(10),
                padding=[dp(10), 0],
            )
            row.bind(size=lambda obj, size: setattr(obj, 'text_size', (size[0] - dp(30), size[1])))
            with row.canvas.after:
                Color(*MUTED_COLOR)
                chevron = Line(width=dp(1.2), cap='round', joint='round')
            row.bind(pos=self._place_chevron(chevron), size=self._place_chevron(chevron))
            row.bind(on_release=lambda _btn, chapter=ch: self.on_pick(chapter))
            self.add_widget(row)
        self.add_widget(Widget())
        self.add_widget(self.summary_button)


class CloseMark(SpringPressMixin, ButtonBehavior, Widget):
    """圆形关闭按钮，里面画一个 ×。"""

    def __init__(self, **kwargs):
        kwargs.setdefault('size_hint', (None, None))
        kwargs.setdefault('size', (dp(34), dp(34)))
        kwargs.setdefault('press_scale', 0.9)
        super().__init__(**kwargs)
        self._setup_spring_surface(FILL_COLOR, dp(17))
        with self.canvas:
            Color(*INK_SOFT)
            self._a = Line(width=dp(1.4), cap='round')
            self._b = Line(width=dp(1.4), cap='round')
        self.bind(pos=self._sync_x, size=self._sync_x)

    def _sync_x(self, *_):
        cx, cy = self.center
        d = dp(5.5)
        self._a.points = [cx - d, cy - d, cx + d, cy + d]
        self._b.points = [cx - d, cy + d, cx + d, cy - d]


class ChapterSheet(ModalView):
    """点章节后从底部弹上来的浮层：圆角顶部、拖动条、衬线正文。"""

    slide = NumericProperty(0.0)

    def __init__(self, chapter, **kwargs):
        width = min(Window.width, COLUMN_MAX_WIDTH + dp(40))
        kwargs.setdefault('size_hint', (None, 0.84))
        kwargs.setdefault('width', width)
        kwargs.setdefault('pos_hint', {'center_x': 0.5, 'y': 0})
        kwargs.setdefault('background', '')
        kwargs.setdefault('background_color', (0, 0, 0, 0))
        kwargs.setdefault('overlay_color', (0.16, 0.12, 0.07, 0.38))
        super().__init__(**kwargs)
        self._shift = Translate(0, 0)
        box = BoxLayout(orientation='vertical', padding=[dp(22), dp(10), dp(22), dp(18)],
                        spacing=dp(8))
        with box.canvas.before:
            PushMatrix()
            box.canvas.before.add(self._shift)
            Color(*SURFACE_BG)
            self._bg = RoundedRectangle(radius=[dp(24), dp(24), 0, 0])
            Color(*_rgb('#D6CBB8'))
            self._grab = RoundedRectangle(radius=[dp(2.5)])
        box.canvas.after.add(PopMatrix())
        box.bind(pos=self._sync_bg, size=self._sync_bg)
        self._box = box

        box.add_widget(Widget(size_hint_y=None, height=dp(10)))
        head = BoxLayout(size_hint_y=None, height=dp(40), spacing=dp(10))
        title = make_label(chapter.title, TEXT_COLOR, 19, bold=True)
        head.add_widget(serif(title))
        close = CloseMark()
        close.bind(on_release=lambda *_: self.dismiss())
        head.add_widget(close)
        box.add_widget(head)
        words = sum(len(line) for line in chapter.content)
        box.add_widget(make_label(f'第 {chapter.index} 章  ·  {words} 字', MUTED_COLOR, 12.5,
                                  height=dp(20)))
        box.add_widget(Hairline())
        body = preview_text(chapter.content, '\u3000\u3000') or '（本章暂无正文）'
        reader = ReadingPane(
            text=body,
            font_size=sp(15.5),
            line_height=1.5,
            color=_rgb('#3A3631'),
            padding=(0, dp(10)),
            font_name=SERIF_FONT,
        )
        box.add_widget(reader)
        self._reader = reader
        self.add_widget(box)
        self.bind(slide=self._apply_slide)
        self._spring = Spring(0.0, lambda v: setattr(self, 'slide', v))
        self._closing = False

    def _sync_bg(self, box, *_):
        self._bg.pos = box.pos
        self._bg.size = (box.width, box.height)
        self._grab.size = (dp(38), dp(5))
        self._grab.pos = (box.center_x - dp(19), box.top - dp(14))

    def _apply_slide(self, *_):
        self._shift.y = -self.slide

    def open(self, *args, **kwargs):
        super().open(*args, **kwargs)
        self.slide = Window.height * 0.84
        self._spring.value = self.slide
        # 带一点回弹的弹簧，像 iOS 的底部浮层
        self._spring.to(0.0, stiffness=230.0, damping=24.0)
        Clock.schedule_once(self._to_top, 0)

    def _to_top(self, _dt):
        self._reader.scroll_y = 1

    def dismiss(self, *args, **kwargs):
        if self._closing:
            return
        self._closing = True
        anim = Animation(slide=self.height + dp(40), d=0.24, t='in_cubic')
        anim.bind(on_complete=lambda *_: ModalView.dismiss(self, animation=False))
        self._spring.target = self.slide
        if self._spring._event is not None:
            self._spring._event.cancel()
            self._spring._event = None
        anim.start(self)


class Toast(BoxLayout):
    """完成后从底部浮起的小提示条，几秒后自己消失。"""

    lift = NumericProperty(0.0)

    def __init__(self, text, **kwargs):
        kwargs.setdefault('size_hint', (None, None))
        kwargs.setdefault('height', dp(44))
        kwargs.setdefault('padding', [dp(18), 0])
        kwargs.setdefault('spacing', dp(10))
        super().__init__(**kwargs)
        label = Label(text=text, color=_rgb('#F6F0E4'), font_size=sp(13.5),
                      size_hint_x=None)
        label.texture_update()
        label.width = label.texture_size[0]
        dot = Widget(size_hint_x=None, width=dp(8))
        with dot.canvas:
            Color(*ACCENT_SOFT)
            star = RoundedRectangle(radius=[dp(1.5)])
        dot.bind(pos=lambda w, *_: setattr(star, 'pos', (w.center_x - dp(3.5), w.center_y - dp(3.5))))
        star.size = (dp(7), dp(7))
        self.add_widget(dot)
        self.add_widget(label)
        self.width = label.width + dp(8) + dp(10) + dp(36)
        with self.canvas.before:
            Color(*INK_COLOR)
            self._bg = RoundedRectangle(radius=[dp(22)])
        self.bind(pos=self._sync, size=self._sync, lift=self._place)
        Window.bind(size=self._place)

    def _sync(self, *_):
        self._bg.pos = self.pos
        self._bg.size = self.size

    def _place(self, *_):
        self.center_x = Window.width / 2.0
        self.y = -self.height + self.lift

    def show(self):
        self.opacity = 0
        Window.add_widget(self)
        self._place()
        up = Animation(lift=self.height + dp(34), opacity=1, d=0.45, t='out_back')
        down = Animation(d=2.6) + Animation(lift=0, opacity=0, d=0.3, t='in_cubic')
        up.bind(on_complete=lambda *_: down.start(self))
        down.bind(on_complete=lambda *_: self._remove())
        up.start(self)

    def _remove(self):
        Window.unbind(size=self._place)
        if self.parent is not None:
            self.parent.remove_widget(self)


def render_text_cover(title, path, size=(1200, 1800)):
    """没选封面时画一张白底黑字的书名封面图（PNG），只用 Kivy 自带的绘图。

    必须在主线程调用。返回保存的路径。
    """
    from kivy.core.text import Label as CoreLabel
    from kivy.graphics import Fbo, ClearColor, ClearBuffers

    width, height = size
    title = (title or '').strip() or '未命名'
    max_w, max_h = width * 0.78, height * 0.6
    font_size = 132
    while True:
        label = CoreLabel(
            text=title,
            font_size=font_size,
            bold=True,
            color=(0.067, 0.067, 0.067, 1),
            halign='center',
            valign='middle',
            text_size=(max_w, None),
            line_height=1.25,
        )
        label.refresh()
        tw, th = label.texture.size
        if (tw <= max_w and th <= max_h) or font_size <= 40:
            break
        font_size -= 8

    fbo = Fbo(size=size)
    with fbo:
        ClearColor(1, 1, 1, 1)
        ClearBuffers()
        Color(1, 1, 1, 1)
        Rectangle(texture=label.texture,
                  pos=((width - tw) / 2.0, (height - th) / 2.0),
                  size=(tw, th))
    fbo.draw()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fbo.texture.save(path, flipped=True)
    return path


ROW_LABEL_WIDTH = dp(64)
ROW_GAP = dp(12)


class MainScreen(BoxLayout):
    """主转换界面"""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.orientation = 'vertical'
        if platform == 'win':
            Window.bind(on_dropfile=self._on_drop_file)
        # Android 文件需要落到应用私有目录；目录属于 App，不属于 MainScreen。
        try:
            running_app = App.get_running_app()
            self.user_data_dir = getattr(
                running_app,
                'user_data_dir',
                str(Path.home() / '.txt2epub')
            )
        except Exception:
            self.user_data_dir = str(Path.home() / '.txt2epub')
        self.is_converting = False
        self._chosen_output_dir = None
        self._confirmed_output = None
        self._pending_conversion = None

        # 纸张底色：上浅下深的渐变，右上角一点古铜色的光
        with self.canvas.before:
            Color(1, 1, 1, 1)
            self._paper = Rectangle(texture=_gradient_texture(PAGE_TOP, PAGE_BOTTOM))
            Color(1, 1, 1, 0.55)
            self._glow = Rectangle(texture=_glow_texture(_rgb('#D9B783')))
        self.bind(pos=self._sync_paper, size=self._sync_paper)

        column = BoxLayout(orientation='vertical', spacing=dp(10))
        self._column = column

        def center_column(*_):
            side = max(dp(16), (self.width - COLUMN_MAX_WIDTH) / 2.0)
            column.padding = [side, dp(20), side, dp(18)]

        self.bind(width=center_column)
        center_column()

        def text_field(hint, **kw):
            return SoftInput(hint_text=hint, size_hint_y=None, height=dp(48),
                             padding=[dp(14), dp(14)], **kw)

        def pill_button(text):
            return SpringButton(
                variant='secondary',
                text=text,
                size_hint=(None, None),
                width=dp(64),
                height=dp(48),
                font_size=sp(13),
            )

        def stacked_field(label_text, widget, button=None):
            box = BoxLayout(orientation='vertical', size_hint_y=None,
                            height=dp(72), spacing=dp(4))
            box.add_widget(field_label(label_text))
            if button is None:
                box.add_widget(widget)
            else:
                row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
                row.add_widget(widget)
                row.add_widget(button)
                box.add_widget(row)
            return box

        self._reveal_targets = []

        # ---- 品牌 ----
        brand = RevealBox(size_hint_y=None, height=dp(56), spacing=dp(14))
        brand.add_widget(BrandMark(pos_hint={'center_y': 0.5}))
        names = BoxLayout(orientation='vertical', spacing=dp(2), padding=[0, dp(4)])
        names.add_widget(serif(make_label('txt2epub', TEXT_COLOR, 24, height=dp(28)),
                               latin=True))
        names.add_widget(make_label('把文本，装订成一本书', MUTED_COLOR, 13, height=dp(18)))
        brand.add_widget(names)
        column.add_widget(brand)
        self._reveal_targets.append(brand)

        # ---- 叠放卡片 ----
        self.deck = StackDeck(size_hint_y=1)
        total = 3

        # 01 源文件
        source_card = DeckCard('源文件', 1, total)
        self.txt_input = SoftInput(hint_text='选择 TXT 小说文件')  # 不显示，保存路径
        self.drop_zone = DropZone(size_hint_y=1)
        self.drop_zone.bind(on_release=self.choose_txt_file)
        self.file_status_label = self.drop_zone.status_label
        source_card.add_widget(self.drop_zone)

        self.cover_input = text_field('可选，不选会自动生成白底黑字封面')
        browse_cover_btn = pill_button('选择')
        browse_cover_btn.bind(on_release=self.choose_cover_file)
        source_card.add_widget(stacked_field('封面图片', self.cover_input, browse_cover_btn))
        self.cover_status_label = make_label('', MUTED_COLOR, 12, height=dp(0))

        self.output_input = text_field('默认与 TXT 同名的 EPUB')
        browse_output_btn = None
        if platform == 'win':
            browse_output_btn = pill_button('选择')
            browse_output_btn.bind(on_release=self.choose_output_file)
        if platform != 'android':
            source_card.add_widget(stacked_field('保存到', self.output_input, browse_output_btn))
        self.deck.add_card(source_card)

        # 02 书籍信息
        meta_card = DeckCard('书籍信息', 2, total)
        self.title_input = text_field('自动从文件名读取')
        meta_card.add_widget(stacked_field('书名', self.title_input))
        pair = BoxLayout(size_hint_y=None, height=dp(72), spacing=dp(12))
        self.author_input = text_field('默认：佚名')
        pair.add_widget(stacked_field('作者', self.author_input))
        self.enc_spinner = SoftSpinner(
            text='自动',
            values=['自动', 'UTF-8', 'GB18030', 'GBK', 'Big5', 'UTF-16'],
            size_hint_y=None,
            height=dp(48),
        )
        pair.add_widget(stacked_field('文字编码', self.enc_spinner))
        self.enc_spinner.bind(text=self._on_encoding_changed)
        meta_card.add_widget(pair)
        meta_card.add_widget(make_label(
            '书名和作者会从文件名自动读出来，可以直接改。编码不确定时保持自动。',
            MUTED_COLOR, 12, wrap=True, size_hint_y=None, height=dp(40)
        ))
        meta_card.add_widget(Widget())
        self.deck.add_card(meta_card)

        # 03 章节识别
        chapter_card = DeckCard('章节识别', 3, total)
        self.preview_btn = SpringButton(
            variant='row',
            text='共识别到 0 章',
            size_hint_y=None,
            height=dp(44),
            radius=dp(10),
            color=INK_SOFT,
            padding=[dp(10), 0],
        )
        self.preview_btn.bind(size=lambda obj, size: setattr(obj, 'text_size', size))
        self.preview_btn.bind(on_release=self.on_preview_clicked)
        self.chapter_list = ChapterList(self.preview_btn, self._open_chapter_sheet)
        chapter_card.add_widget(self.chapter_list)
        self.deck.add_card(chapter_card)

        self.deck.finish()
        column.add_widget(self.deck)
        self._reveal_targets.append(self.deck)
        self.page_dots = PageDots(self.deck)
        column.add_widget(self.page_dots)

        # ---- 生成 ----
        action_card = Card(padding=[dp(16), dp(14), dp(16), dp(8)], spacing=dp(8))
        self.status_label = make_label('就绪 · 先选一个 TXT 文件', TEXT_COLOR, 13.5,
                                       height=dp(22))
        self.status_label.bind(text=self._tint_status)
        action_card.add_widget(self.status_label)
        self.progress_bar = SoftProgressBar(max=1.0, value=0, size_hint_y=None, height=dp(4))
        action_card.add_widget(self.progress_bar)
        meter = BoxLayout(size_hint_y=None, height=dp(18))
        self.progress_detail_label = make_label('当前阶段：等待开始', MUTED_COLOR, 11.5)
        self.progress_percent_label = make_label('转换进度：0%', MUTED_COLOR, 11.5,
                                                 halign='right')
        self.progress_percent_label.size_hint_x = None
        self.progress_percent_label.width = dp(110)
        meter.add_widget(self.progress_detail_label)
        meter.add_widget(self.progress_percent_label)
        action_card.add_widget(meter)
        self.convert_btn = SpringButton(variant='primary', text='生成 EPUB',
                                        size_hint_y=None, height=dp(52), font_size=sp(15.5))
        self.convert_btn.bind(on_release=self.on_convert_clicked)
        action_card.add_widget(self.convert_btn)
        extras = BoxLayout(size_hint_y=None, height=dp(38), spacing=dp(8))
        reset_btn = SpringButton(variant='ghost', text='重新选择', font_size=sp(13.5))
        reset_btn.bind(on_release=self.reset_selection)
        self.view_log_btn = SpringButton(variant='ghost', text='查看日志', font_size=sp(13.5))
        self.view_log_btn.bind(on_release=self.show_full_log)
        extras.add_widget(reset_btn)
        extras.add_widget(self.view_log_btn)
        action_card.add_widget(extras)
        column.add_widget(action_card)
        self._reveal_targets.append(action_card)

        # 日志不再占地方，点“查看日志”时完整显示
        self.log_console = SoftInput(text='[系统日志]\n', multiline=True, readonly=True)

        self.status_label.bind(text=self._maybe_toast)
        self.add_widget(column)
        Clock.schedule_once(self._play_intro, 0)
        self.request_android_permissions()

    @staticmethod
    def _is_blank_file(path):
        try:
            if os.path.getsize(path) == 0:
                return True
            if os.path.getsize(path) > 64 * 1024:
                return False
            with open(path, 'rb') as handle:
                raw = handle.read()
        except OSError:
            return False
        for codec in ('utf-8-sig', 'utf-16', 'gb18030'):
            try:
                return not raw.decode(codec).strip()
            except UnicodeError:
                continue
        return False

    def _on_encoding_changed(self, *_):
        txt_path = self.txt_input.text.strip()
        if txt_path and os.path.isfile(txt_path) and not self.is_converting:
            self.chapter_list.set_chapters([])
            self.preview_btn.text = '正在识别章节…'
            self._analyze_for_cards(txt_path)

    def _sync_paper(self, *_):
        self._paper.pos = self.pos
        self._paper.size = self.size
        glow = max(self.width, self.height) * 0.9
        self._glow.size = (glow, glow)
        self._glow.pos = (self.right - glow * 0.62, self.top - glow * 0.6)

    def _open_chapter_sheet(self, chapter):
        ChapterSheet(chapter).open()

    def _maybe_toast(self, _label, text):
        if text.startswith('✓ EPUB'):
            name = Path(self.output_input.text.strip()).name or 'EPUB'
            Toast(f'已生成 {name}').show()

    def reset_selection(self, *_):
        if self.is_converting:
            return
        for field in (self.txt_input, self.cover_input, self.output_input,
                      self.title_input, self.author_input):
            field.text = ''
        self.drop_zone.reset()
        self.chapter_list.set_chapters([])
        self.preview_btn.text = '共识别到 0 章'
        self.progress_bar.value = 0
        self.progress_percent_label.text = '转换进度：0%'
        self.progress_detail_label.text = '当前阶段：等待开始'
        self.status_label.text = '就绪 · 先选一个 TXT 文件'
        self.deck.go(0)

    def _analyze_for_cards(self, txt_path):
        # 选好文件后在后台识别章节，填进第三张卡
        encoding = self._get_encoding()

        def worker():
            try:
                result = analyze_txt(txt_path, encoding=encoding)
                chapters = result.to_legacy_dict()['chapters']
            except Exception as exc:
                def failed(_dt, err=exc):
                    if self.txt_input.text.strip() != txt_path:
                        return
                    self.preview_btn.text = '章节识别失败  ·  点这里重试'
                    self.append_log(f'✗ 章节识别失败：{err}')
                Clock.schedule_once(failed)
                return

            def fill(_dt):
                if (self.txt_input.text.strip() != txt_path
                        or self._get_encoding() != encoding):
                    return
                self.chapter_list.set_chapters(chapters)
                self.preview_btn.text = f'共识别到 {len(chapters)} 章  ·  看全部目录'

            Clock.schedule_once(fill)

        threading.Thread(target=worker, daemon=True).start()

    def _play_intro(self, _dt):
        for index, widget in enumerate(self._reveal_targets):
            widget.reveal(0.04 + index * 0.06)

    @staticmethod
    def _tint_caption(label, text):
        label.color = TEXT_COLOR if text.startswith('已选择') else MUTED_COLOR

    @staticmethod
    def _tint_status(label, text):
        if text.startswith(('错误', '转换失败', '解析失败', '✗', '请选择有效')):
            label.color = DANGER_COLOR
        elif text.startswith('✓') or text.startswith('解析成功'):
            label.color = SUCCESS_COLOR
        else:
            label.color = TEXT_COLOR

    def request_android_permissions(self):
        """Android 使用系统文件选择器，不依赖旧版共享存储权限。"""
        if platform == 'android':
            self.append_log("✓ Android 将使用系统文件选择器读取文件")
    
    def show_full_log(self, instance):
        sheet = Sheet(title='系统日志', size_hint=(0.94, 0.88))
        log_view = ReadingPane(
            text=self.log_console.text.rstrip('\n'),
            font_size=sp(12.5),
            color=_rgb('#55524C'),
            line_height=1.3,
            padding=(dp(14), dp(12)),
            fill=True,
            stick_to_end=True,
        )
        close_button = SpringButton(
            variant='primary',
            text='关闭',
            size_hint_y=None,
            height=dp(48),
        )
        sheet.card.add_widget(log_view)
        sheet.card.add_widget(close_button)
        close_button.bind(on_release=sheet.dismiss)
        sheet.open()

    def append_log(self, text: str):
        """添加日志到控制台"""
        self.log_console.text += text + '\n'
        self.log_console.cursor = (0, len(self.log_console.text))
        self.log_console.scroll_y = 0
    
    @staticmethod
    def _format_file_size(path):
        try:
            size = os.path.getsize(path)
        except OSError:
            return '大小未知'
        units = ('B', 'KB', 'MB', 'GB')
        value = float(size)
        for unit in units:
            if value < 1024 or unit == units[-1]:
                return f'{value:.1f} {unit}' if unit != 'B' else f'{int(value)} B'
            value /= 1024
        return '大小未知'

    def _apply_txt_selection(self, path):
        if isinstance(path, bytes):
            path = path.decode('utf-8', errors='replace')
        path = os.path.abspath(os.path.normpath(str(path)))
        if self.is_converting:
            self.status_label.text = '正在转换，完成后再换文件'
            return
        if not os.path.isfile(path) or not path.lower().endswith('.txt'):
            self.status_label.text = '请选择有效的 TXT 文件'
            self.append_log('✗ 选择的文件不是 TXT')
            return
        if self._is_blank_file(path):
            self.status_label.text = '错误: 这个 TXT 是空的，换一个文件吧'
            self.append_log(f'✗ 文件没有内容：{path}')
            return

        self.txt_input.text = path
        p = Path(path)

        metadata = extract_metadata(p)
        self.title_input.text = metadata["title"]
        self.author_input.text = metadata["author"]

        if platform == 'android':
            self.output_input.text = ''
        else:
            # 用过「选择」挑文件夹的话，新文件也存到那里，只换文件名
            folder = self._chosen_output_dir
            if folder and os.path.isdir(folder):
                self.output_input.text = str(Path(folder) / f'{p.stem}.epub')
            else:
                self.output_input.text = str(p.with_suffix('.epub'))
        self.status_label.text = f'已选择文件：{p.name}'
        self.append_log(f'已选择 TXT 文件：{path}')
        self.drop_zone.show_file(p.name, self._format_file_size(path))
        self.chapter_list.set_chapters([])
        self.preview_btn.text = '正在识别章节…'
        self._analyze_for_cards(path)

    def _windows_open_file(self, title, filetypes, initialdir=None):
        # Windows 原生文件选择器；不再维护自制文件浏览器。
        try:
            import tkinter as tk
            from tkinter import filedialog

            root = tk.Tk()
            root.withdraw()
            root.attributes('-topmost', True)
            try:
                return filedialog.askopenfilename(
                    title=title,
                    initialdir=initialdir or str(Path.home()),
                    filetypes=filetypes
                )
            finally:
                root.destroy()
        except Exception as exc:
            self.append_log(f'✗ 无法打开 Windows 原生文件选择器：{exc}')
            return ''

    def _windows_save_file(self, title, initialdir, initialfile):
        # Windows 原生“另存为”对话框；同名文件已存在时系统会先询问是否覆盖。
        try:
            import tkinter as tk
            from tkinter import filedialog

            root = tk.Tk()
            root.withdraw()
            root.attributes('-topmost', True)
            try:
                return filedialog.asksaveasfilename(
                    title=title,
                    initialdir=initialdir,
                    initialfile=initialfile,
                    defaultextension='.epub',
                    filetypes=[('EPUB 电子书', '*.epub'), ('所有文件', '*.*')]
                )
            finally:
                root.destroy()
        except Exception as exc:
            self.append_log(f'✗ 无法打开 Windows 保存对话框：{exc}')
            return ''

    def choose_output_file(self, instance):
        current = self.output_input.text.strip()
        txt_path = self.txt_input.text.strip()
        if current:
            initial = Path(current)
        elif txt_path:
            initial = Path(txt_path).with_suffix('.epub')
        else:
            initial = Path.home() / 'output.epub'
        initialdir = str(initial.parent) if initial.parent.is_dir() else str(Path.home())

        path = self._windows_save_file('选择 EPUB 保存位置', initialdir, initial.name)
        if path:
            path = os.path.abspath(os.path.normpath(path))
            if not path.lower().endswith('.epub'):
                path += '.epub'
            self.output_input.text = path
            self._chosen_output_dir = os.path.dirname(path)
            # 保存对话框已经问过要不要覆盖，这个路径就照用户选的写
            self._confirmed_output = path
            self.append_log(f'EPUB 将保存到：{path}')

    def _on_drop_file(self, window, path, *args):
        self._apply_txt_selection(path)

    def choose_txt_file(self, instance):
        if platform == 'android':
            self._open_android_picker(
                mime_type='*/*',
                callback=self._apply_txt_selection,
                allowed_suffixes=('.txt',),
                title='选择 TXT 文件'
            )
            return

        if platform == 'win':
            parent = Path(self.txt_input.text).parent
            initialdir = str(parent) if self.txt_input.text and parent.is_dir() else str(Path.home())
            path = self._windows_open_file(
                '选择 TXT 小说文件',
                [('TXT 文本文件', '*.txt'), ('所有文件', '*.*')],
                initialdir
            )
            if path:
                self._apply_txt_selection(path)
            return

        popup = CustomFileChooserPopup(
            '选择 TXT 小说文件',
            ['*.txt', '*.TXT'],
            self._apply_txt_selection
        )
        popup.open()

    def choose_cover_file(self, instance):
        def on_selected(path):
            self.cover_input.text = path
            self.cover_status_label.text = (
                f'已选择图片封面：{Path(path).name}  ·  {self._format_file_size(path)}'
            )
            self.append_log(f'已选择封面图片：{path}')

        if platform == 'android':
            self._open_android_picker(
                mime_type='image/*',
                callback=on_selected,
                allowed_suffixes=('.jpg', '.jpeg', '.png'),
                title='选择封面图片'
            )
            return

        if platform == 'win':
            path = self._windows_open_file(
                '选择封面图片',
                [('图片文件', '*.jpg;*.jpeg;*.png'), ('所有文件', '*.*')],
                str(Path.home())
            )
            if path:
                on_selected(path)
            return

        popup = CustomFileChooserPopup(
            '选择封面图片',
            ['*.jpg', '*.jpeg', '*.png', '*.JPG', '*.PNG'],
            on_selected
        )
        popup.open()

    def _open_android_picker(self, mime_type, callback, allowed_suffixes, title):
        """调用 Android 系统文件选择器，并复制 URI 到应用私有目录。"""
        try:
            from android import activity
            from jnius import autoclass

            self._android_picker_callback = callback
            self._android_picker_suffixes = tuple(s.lower() for s in allowed_suffixes)
            self._android_picker_title = title
            self._android_picker_activity = activity

            try:
                activity.unbind(on_activity_result=self._on_android_activity_result)
            except Exception:
                pass
            activity.bind(on_activity_result=self._on_android_activity_result)

            Intent = autoclass('android.content.Intent')
            intent = Intent()
            intent.setAction('android.intent.action.OPEN_DOCUMENT')
            intent.addCategory('android.intent.category.OPENABLE')
            intent.setType(mime_type)
            intent.addFlags(1)
            PythonActivity = autoclass('org.kivy.android.PythonActivity')
            PythonActivity.mActivity.startActivityForResult(intent, 4101)
        except Exception as exc:
            self.append_log(f"✗ 无法打开 Android 文件选择器: {exc}")

    def _open_android_save_picker(self, filename):
        """调用 Android 系统保存对话框选择 EPUB 输出位置。"""
        try:
            from android import activity
            from jnius import autoclass

            self._android_picker_activity = activity
            try:
                activity.unbind(on_activity_result=self._on_android_activity_result)
            except Exception:
                pass
            activity.bind(on_activity_result=self._on_android_activity_result)

            Intent = autoclass('android.content.Intent')
            Bundle = autoclass('android.os.Bundle')
            intent = Intent()
            intent.setAction('android.intent.action.CREATE_DOCUMENT')
            intent.addCategory('android.intent.category.OPENABLE')
            intent.setType('application/epub+zip')

            # 不使用 putExtra 的重载推断，强制以 Java String 写入 EXTRA_TITLE。
            extras = Bundle()
            extras.putString('android.intent.extra.TITLE', str(filename))
            intent.putExtras(extras)
            intent.addFlags(2)  # FLAG_GRANT_WRITE_URI_PERMISSION

            actual_title = intent.getCharSequenceExtra(
                'android.intent.extra.TITLE'
            )
            self.append_log(f'[诊断] Action = {intent.getAction()}')
            self.append_log(f'[诊断] MIME = {intent.getType()}')
            self.append_log(f'[诊断] EXTRA_TITLE = {actual_title}')

            PythonActivity = autoclass('org.kivy.android.PythonActivity')
            PythonActivity.mActivity.startActivityForResult(intent, 4102)
            self.append_log('[2] Android 保存文件选择器已打开')
        except Exception as exc:
            self._pending_conversion = None
            self.append_log(f"✗ 无法打开 Android 保存对话框: {exc}")

    def _on_android_activity_result(self, request_code, result_code, intent):
        """处理 Android 系统选择器结果。"""
        if request_code == 4102:
            self._finish_android_save(result_code, intent)
            return
        if request_code != 4101:
            return

        activity = getattr(self, '_android_picker_activity', None)
        callback = getattr(self, '_android_picker_callback', None)
        self._android_picker_callback = None
        if activity:
            try:
                activity.unbind(on_activity_result=self._on_android_activity_result)
            except Exception:
                pass

        if not intent or not callback:
            return

        try:
            self._append_log_async(f'[3] 收到 Activity Result 回调，resultCode={result_code}')
            from jnius import autoclass
            Activity = autoclass('android.app.Activity')
            if result_code != Activity.RESULT_OK:
                return

            uri = intent.getData()
            if uri is None:
                raise ValueError('系统没有返回文件 URI')

            copied_path = self._copy_android_uri(uri)
            suffixes = getattr(self, '_android_picker_suffixes', ())
            if suffixes and not copied_path.lower().endswith(suffixes):
                raise ValueError(
                    f"请选择 {', '.join(suffixes)} 文件，当前文件不符合类型要求"
                )

            Clock.schedule_once(lambda dt: callback(copied_path))
        except Exception as exc:
            Clock.schedule_once(
                lambda dt, msg=str(exc): self.append_log(f"✗ 读取 Android 文件失败: {msg}")
            )

    def _copy_android_uri(self, uri):
        """将 content:// URI 复制为应用私有目录中的普通文件路径。"""
        from jnius import autoclass

        PythonActivity = autoclass('org.kivy.android.PythonActivity')
        resolver = PythonActivity.mActivity.getContentResolver()
        display_name = 'imported_file'
        cursor = None
        try:
            cursor = resolver.query(uri, ['_display_name'], None, None, None)
            if cursor and cursor.moveToFirst():
                index = cursor.getColumnIndex('_display_name')
                if index >= 0:
                    display_name = str(cursor.getString(index))
        finally:
            if cursor:
                cursor.close()

        suffix = Path(display_name).suffix.lower()
        allowed = getattr(self, '_android_picker_suffixes', ())
        if allowed and suffix not in allowed:
            suffix = allowed[0]

        safe_stem = re.sub(r'[\\/:*?"<>|]+', '_', Path(display_name).stem).strip()
        safe_stem = safe_stem[:80] or 'imported_file'
        import_dir = Path(self.user_data_dir) / 'imports'
        import_dir.mkdir(parents=True, exist_ok=True)
        destination = import_dir / f'{safe_stem}{suffix}'
        if destination.exists():
            destination = import_dir / f'{safe_stem}_{uuid.uuid4().hex[:8]}{suffix}'

        input_stream = resolver.openInputStream(uri)
        if input_stream is None:
            raise OSError('无法打开系统文件流')

        try:
            with open(destination, 'wb') as output:
                buffer = bytearray(64 * 1024)
                while True:
                    count = input_stream.read(buffer)
                    if count is None or count <= 0:
                        break
                    output.write(bytes(buffer[:count]))
        finally:
            input_stream.close()

        return str(destination)

    def _query_android_document_info(self, uri):
        from jnius import autoclass
        PythonActivity = autoclass('org.kivy.android.PythonActivity')
        resolver = PythonActivity.mActivity.getContentResolver()
        cursor = None
        info = {'display_name': '', 'mime_type': '', 'size': None}
        try:
            cursor = resolver.query(
                uri,
                ['_display_name', 'mime_type', '_size'],
                None,
                None,
                None
            )
            if cursor and cursor.moveToFirst():
                for key in ('_display_name', 'mime_type', '_size'):
                    index = cursor.getColumnIndex(key)
                    if index < 0:
                        continue
                    if key == '_size':
                        if not cursor.isNull(index):
                            info['size'] = int(cursor.getLong(index))
                    else:
                        info['display_name' if key == '_display_name' else 'mime_type'] = str(
                            cursor.getString(index)
                        )
        finally:
            if cursor:
                cursor.close()
        return info

    def _finish_android_save(self, result_code, intent):
        """接收系统保存位置，并启动转换。"""
        activity = getattr(self, '_android_picker_activity', None)
        if activity:
            try:
                activity.unbind(on_activity_result=self._on_android_activity_result)
            except Exception:
                pass

        pending = self._pending_conversion
        self._pending_conversion = None
        if not pending or not intent:
            return

        try:
            from jnius import autoclass
            Activity = autoclass('android.app.Activity')
            if result_code != Activity.RESULT_OK:
                self._append_log_async('已取消选择 EPUB 保存位置')
                return

            uri = intent.getData()
            if uri is None:
                raise ValueError('系统没有返回 EPUB 保存 URI')
            self._append_log_async(f'[5] 保存 URI = {uri.toString()}')
            before_info = self._query_android_document_info(uri)
            self._append_log_async('[系统文档信息]')
            self._append_log_async(f"DISPLAY_NAME = {before_info['display_name']}")
            self._append_log_async(f"MIME_TYPE = {before_info['mime_type']}")
            self._append_log_async(f"SIZE = {before_info['size']}")

            pending['save_uri'] = uri
            temp_dir = Path(self.user_data_dir) / 'exports'
            temp_dir.mkdir(parents=True, exist_ok=True)
            temp_path = temp_dir / f'{uuid.uuid4().hex}.epub'
            self._append_log_async(f'[6] 临时 EPUB 路径 = {temp_path}')
            # Activity 回调线程不能直接改 Kivy 控件，转换启动必须回到主线程。
            Clock.schedule_once(
                lambda dt: self._start_conversion(pending, str(temp_path))
            )
        except Exception as exc:
            self._append_log_async(f'✗ 设置 EPUB 保存位置失败: {exc}')

    def _write_android_uri(self, uri, source_path, progress_callback=None, log_callback=None):
        """通过 ContentResolver 把非空临时 EPUB 完整写入 content:// URI。"""
        from jnius import autoclass

        source = Path(source_path)
        if not source.exists():
            raise FileNotFoundError(f'临时 EPUB 不存在：{source}')
        source_size = source.stat().st_size
        if source_size <= 0:
            raise RuntimeError('写入前发现临时 EPUB 为 0 字节')

        PythonActivity = autoclass('org.kivy.android.PythonActivity')
        resolver = PythonActivity.mActivity.getContentResolver()
        if log_callback:
            log_callback(f'[12] 准备打开 ContentResolver OutputStream：{uri.toString()}')
        output_stream = resolver.openOutputStream(uri)
        if output_stream is None:
            raise OSError('无法打开 EPUB 输出流')
        if log_callback:
            log_callback('[13] OutputStream 打开成功')

        written = 0
        try:
            with open(source, 'rb') as input_file:
                if log_callback:
                    log_callback(f'[14] 开始复制 EPUB：{source_size:,} bytes')
                while True:
                    chunk = input_file.read(256 * 1024)
                    if not chunk:
                        break
                    output_stream.write(chunk)
                    written += len(chunk)
                    if progress_callback:
                        progress_callback(
                            96 + int(min(written / source_size, 1.0) * 3),
                            f'正在写入保存位置... {written:,} / {source_size:,} bytes'
                        )
            output_stream.flush()
            if log_callback:
                log_callback('[16] flush 完成')
        finally:
            output_stream.close()
            if log_callback:
                log_callback('[17] OutputStream 已关闭')

        if written <= 0:
            raise RuntimeError('写入 Android URI 的字节数为 0')
        if written != source_size:
            raise RuntimeError(
                f'EPUB 写入不完整：{written:,}/{source_size:,} bytes'
            )
        if log_callback:
            log_callback(f'[18] EPUB 保存成功：{written:,} bytes')
        return written

    def _get_encoding(self) -> str:
        sp_text = self.enc_spinner.text
        if 'auto' in sp_text or '自动' in sp_text:
            return 'auto'
        return sp_text
    
    def on_preview_clicked(self, instance):
        txt_path = self.txt_input.text.strip()
        if not txt_path or not os.path.exists(txt_path):
            self.status_label.text = "错误: 请先选择有效的 TXT 文件"
            self.append_log("✗ 错误: TXT 文件不存在")
            return
        
        self.status_label.text = "正在快速解析章节与目录..."
        self.append_log("正在解析章节...")
        
        def worker():
            try:
                res = analyze_txt(txt_path, encoding=self._get_encoding()).to_legacy_dict()
                def show_popup(dt):
                    self.status_label.text = f"解析成功: 共 {len(res['chapters'])} 章"
                    self.append_log(f"✓ 章节解析完成: 共 {len(res['chapters'])} 章, 编码={res['encoding']}")
                    modal = ChapterPreviewModal(res)
                    modal.open()
                Clock.schedule_once(show_popup)
            except Exception as e:
                # 默认参数把异常先存下来：except 块结束后 Python 会删掉 e
                def show_err(dt, error=e):
                    self.status_label.text = f"解析失败: {error}"
                    self.append_log(f"✗ 错误: {error}")
                Clock.schedule_once(show_err)
        
        threading.Thread(target=worker, daemon=True).start()
    
    @staticmethod
    def _suggested_epub_filename(value):
        raw = str(value or '').strip()
        if os.path.isfile(raw) or raw.lower().endswith('.txt'):
            raw = Path(raw).stem
        stem = raw or 'output'
        # Android 文件名只禁止 NUL 和路径分隔符；保留正常中文标点、
        # 书名号、方括号、全角冒号和破折号。
        safe = re.sub(r'[\x00-\x1f/\\]+', '_', stem)
        safe = re.sub(r'\s+', ' ', safe).strip(' .')
        safe = safe[:100] or 'output'
        return f'{safe}.epub'

    def on_convert_clicked(self, instance):
        if self.is_converting:
            return

        txt_path = self.txt_input.text.strip()
        if not txt_path or not os.path.exists(txt_path):
            self.status_label.text = "错误: 请先选择有效的 TXT 文件"
            return

        cover_path = self.cover_input.text.strip() or None
        if cover_path and Path(cover_path).suffix.lower() not in ('.jpg', '.jpeg', '.png'):
            self.status_label.text = '错误: 封面只支持 JPG 或 PNG 图片'
            self.append_log(f'✗ 封面格式不支持：{cover_path}')
            return
        title = self.title_input.text.strip()
        author = self.author_input.text.strip()
        enc = self._get_encoding()
        out_path = self.output_input.text.strip()

        pending = {
            'input_path': txt_path,
            'title': title,
            'author': author,
            'encoding': enc,
            'cover_path': cover_path,
        }

        if platform == 'android' and not out_path:
            self._pending_conversion = pending
            self.status_label.text = '请选择 EPUB 保存位置'
            self.progress_detail_label.text = '当前阶段：等待保存位置'
            raw_title = title or Path(txt_path).stem or 'output'
            suggested_name = self._suggested_epub_filename(raw_title)
            intent_title = Path(suggested_name).stem
            self.append_log('[1] 开始请求 EPUB 保存位置')
            self.append_log(f"[文件名诊断] 原始书名 = '{raw_title}'")
            self.append_log(f"[文件名诊断] 清洗后书名 = '{intent_title}'")
            self.append_log(f'[4] 建议保存文件名 = {suggested_name}')
            self._open_android_save_picker(intent_title)
            return

        if not out_path:
            out_path = str(Path(txt_path).with_suffix('.epub'))
        out_path = self._avoid_overwrite(out_path)
        self.output_input.text = out_path

        self._start_conversion(pending, out_path)

    def _avoid_overwrite(self, out_path):
        # 同名 EPUB 已存在时另存为「书名 (2).epub」，不动旧文件
        out_path = os.path.abspath(os.path.normpath(out_path))
        confirmed = self._confirmed_output
        self._confirmed_output = None  # 只认一次，下次转换不再悄悄覆盖
        if not os.path.exists(out_path) or out_path == confirmed:
            return out_path
        target = Path(out_path)
        n = 2
        while True:
            candidate = target.with_name(f'{target.stem} ({n}){target.suffix}')
            if not candidate.exists():
                self.append_log(f'已有同名文件，改存为：{candidate.name}')
                return str(candidate)
            n += 1

    def _append_log_async(self, message):
        Clock.schedule_once(lambda dt, msg=message: self.append_log(msg))

    def _delete_android_uri(self, uri):
        from jnius import autoclass
        PythonActivity = autoclass('org.kivy.android.PythonActivity')
        resolver = PythonActivity.mActivity.getContentResolver()
        resolver.delete(uri, None, None)

    def _prepare_default_cover(self, pending):
        # 没选封面时，画一张白底黑字的书名图当封面，书架上才有缩略图
        chosen = pending.get('cover_path')
        if chosen and os.path.isfile(chosen):
            return
        if chosen:
            self.append_log(f'找不到封面图片，改用自动封面：{chosen}')
            pending['cover_path'] = None
        title = pending.get('title') or Path(pending['input_path']).stem
        cover_file = Path(self.user_data_dir) / 'covers' / 'auto_cover.png'
        try:
            render_text_cover(title, str(cover_file))
        except Exception as exc:
            self.append_log(f'✗ 自动封面生成失败，改用文字封面页：{exc}')
            return
        if cover_file.is_file() and cover_file.stat().st_size > 0:
            pending['cover_path'] = str(cover_file)
            self.append_log(f'已自动生成白底黑字封面：{title}')

    def _start_conversion(self, pending, out_path):
        self._prepare_default_cover(pending)
        self.is_converting = True
        self.convert_btn.disabled = True
        self.preview_btn.disabled = True
        self.progress_bar.value = 0.02
        self.progress_percent_label.text = '转换进度：2%'
        self.progress_detail_label.text = '当前阶段：准备转换'
        self.status_label.text = '正在读取 TXT...'
        self._last_progress_log = -5
        self.append_log('\n======== 开始转换 ========')
        self.append_log(f"输入: {pending['input_path']}")
        self.append_log(f"输出: {out_path}")
        if pending.get('save_uri') is not None:
            self.append_log('[6] 准备启动后台转换线程')

        def progress_cb(percent: int, msg: str):
            def update_ui(dt):
                ui_percent = max(0, min(100, int(percent)))
                if pending.get('save_uri') is not None:
                    ui_percent = min(ui_percent, 96)
                fraction = ui_percent / 100.0
                self.progress_bar.value = max(0.0, min(1.0, fraction))
                self.progress_percent_label.text = f'转换进度：{ui_percent}%'
                self.progress_detail_label.text = f'当前阶段：{msg}'
                self.status_label.text = msg
                if (
                    ui_percent >= self._last_progress_log + 5
                    or ui_percent >= 96
                    or msg.startswith('✓')
                ):
                    self.append_log(f'[{ui_percent}%] {msg}')
                    self._last_progress_log = ui_percent
            Clock.schedule_once(update_ui)

        def worker():
            result_path = None
            try:
                self._append_log_async('[7] 后台转换线程已启动')
                conversion = convert_txt_to_epub(
                    txt_path=pending["input_path"],
                    output_path=out_path,
                    options=ConvertOptions(
                        title=pending["title"] or None,
                        author=pending["author"] or None,
                        encoding=pending["encoding"],
                        cover_path=pending["cover_path"],
                    ),
                    progress_callback=progress_cb,
                )
                result_path = conversion.output_path

                structure = validate_epub(result_path)
                self._append_log_async('[EPUB结构校验]')
                self._append_log_async('✓ ZIP有效')
                self._append_log_async('✓ mimetype正确')
                self._append_log_async('✓ container.xml存在')
                result_size = os.path.getsize(result_path)
                if result_size <= 0:
                    raise RuntimeError('生成的临时 EPUB 为 0 字节')
                self._append_log_async(
                    f'[11] 临时 EPUB 大小：{result_size:,} bytes'
                )

                if pending.get('save_uri') is not None:
                    progress_cb(96, '正在写入保存位置...')
                    written = self._write_android_uri(
                        pending['save_uri'],
                        result_path,
                        progress_callback=progress_cb,
                        log_callback=self._append_log_async
                    )
                    if written != result_size:
                        raise RuntimeError(
                            f'EPUB 写入不完整：{written:,}/{result_size:,} bytes'
                        )
                    final_info = self._query_android_document_info(
                        pending['save_uri']
                    )
                    self._append_log_async('[最终校验]')
                    self._append_log_async(
                        f"DISPLAY_NAME = {final_info['display_name']}"
                    )
                    self._append_log_async(
                        f"MIME_TYPE = {final_info['mime_type']}"
                    )
                    self._append_log_async(
                        f"SIZE = {final_info['size']}"
                    )
                    if (
                        final_info['size'] is not None
                        and final_info['size'] != written
                    ):
                        raise RuntimeError(
                            f"最终文件大小不一致：{final_info['size']}/{written} bytes"
                        )
                    try:
                        os.remove(result_path)
                    except OSError:
                        pass
                else:
                    progress_cb(100, 'EPUB 已完成结构校验')

                def on_done(dt):
                    self.is_converting = False
                    self.convert_btn.disabled = False
                    self.preview_btn.disabled = False
                    self.progress_bar.value = 1.0
                    self.progress_percent_label.text = '转换进度：100%'
                    self.progress_detail_label.text = '当前阶段：完成'
                    self.status_label.text = '✓ EPUB 保存完成'
                    self.append_log('✓ EPUB 转换成功')
                    if pending.get('save_uri') is not None:
                        self.append_log('✓ 文件已保存到系统选择的位置，写入字节数已校验')
                    else:
                        self.append_log(f'文件位置: {result_path}')
                    self.append_log('========================\n')
                Clock.schedule_once(on_done)
            except Exception as exc:
                error_msg = str(exc)
                if pending.get('save_uri') is not None:
                    try:
                        self._delete_android_uri(pending['save_uri'])
                        self._append_log_async('已尝试清理系统创建的空 EPUB 文件')
                    except Exception as cleanup_error:
                        self._append_log_async(
                            f'保存失败，空文件清理失败：{cleanup_error}'
                        )
                def on_fail(dt, msg=error_msg):
                    self.is_converting = False
                    self.convert_btn.disabled = False
                    self.preview_btn.disabled = False
                    self.progress_bar.value = 0
                    self.progress_percent_label.text = '转换进度：0%'
                    self.progress_detail_label.text = '当前阶段：失败'
                    self.status_label.text = f'转换失败: {msg}'
                    self.append_log(f'✗ 转换过程中出现异常: {msg}\n')
                Clock.schedule_once(on_fail)

        threading.Thread(target=worker, daemon=True).start()



APP_ICON = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'assets', 'icon', 'icon.png')


class TXT2EPUBApp(App):
    """TXT 转 EPUB 应用程序"""
    title = 'TXT转EPUB'
    icon = APP_ICON if os.path.isfile(APP_ICON) else ''
    
    def build(self):
        Window.clearcolor = PAGE_BG
        return MainScreen()


if __name__ == '__main__':
    TXT2EPUBApp().run()
