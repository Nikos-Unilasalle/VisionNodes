"""
DataFrame Plot — generic charting node.

df_plot : one node, many chart types, rendered in the node body + image output.
    Chart types: Line, Bar, Scatter, Histogram, Box, Area, Pie.
    Pick X column + one or more Y columns (comma-separated) and tune the look.
    Renders directly in the node body (base64 `preview`) AND emits a BGR image
    on `main` for wiring into Output Display / export.

Self-contained: matplotlib Agg backend, no cross-plugin imports.
"""
import io
import base64
import numpy as np
import cv2
from registry import vision_node, NodeProcessor, send_notification

_NOTIF_ID = 'df_plot'

_CMAPS   = ['tab10', 'Set1', 'Set2', 'viridis', 'plasma', 'coolwarm', 'RdYlGn', 'inferno', 'magma', 'YlOrRd']
_CLABELS = ['Tab10', 'Set1', 'Set2', 'Viridis', 'Plasma', 'Coolwarm', 'RdYlGn', 'Inferno', 'Magma', 'YlOrRd']

_CHART_TYPES = [
    'Line', 'Bar', 'Scatter', 'Histogram', 'Box', 'Area', 'Pie',
    'Heatmap (2D)', 'Heatmap (Matrix)', 'Bipartite Flow',
]

# Above this many distinct values a numeric hue column is drawn with a colorbar
# instead of one scatter call + legend entry per class.
_MAX_HUE_CLASSES = 20

# Node body colour (BaseNode bg). The in-node preview is rendered on this so the
# chart blends into the node, giving a transparent look.
_NODE_BG = '#2c333f'


def _style_rc(bg):
    """Matplotlib rc for a background mode: 'node' | 'white' | 'transparent' | 'dark'.

    Colours (text, edges, grid) are driven entirely through rc so every renderer
    inherits them — no hard-coded greys in the chart code.
    """
    if bg in ('white', 'transparent'):
        fg, face, edge, grid = '#222222', '#ffffff', '#cccccc', '#dddddd'
    elif bg == 'dark':
        fg, face, edge, grid = '#cccccc', '#1e1e1e', '#555555', '#333333'
    else:  # node
        fg, face, edge, grid = '#d2d6dc', _NODE_BG, '#4f5b6b', '#3a414d'
    return {
        'figure.facecolor': face, 'axes.facecolor': face, 'savefig.facecolor': face,
        'axes.edgecolor': edge, 'axes.labelcolor': fg,
        'text.color': fg, 'xtick.color': fg, 'ytick.color': fg,
        'grid.color': grid, 'grid.linestyle': '--', 'grid.linewidth': 0.5,
        'legend.facecolor': face, 'legend.edgecolor': edge,
        'boxplot.medianprops.color': fg,
    }


def _get_mpl():
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    return matplotlib, plt


def _fig_to_img(fig, dpi=100, transparent=False) -> np.ndarray:
    """Render a figure to a BGR (or BGRA when transparent) uint8 array."""
    buf = io.BytesIO()
    fig.savefig(buf, format='png', bbox_inches='tight', dpi=dpi, transparent=transparent)
    buf.seek(0)
    arr = np.frombuffer(buf.read(), dtype=np.uint8)
    buf.close()
    flag = cv2.IMREAD_UNCHANGED if transparent else cv2.IMREAD_COLOR
    img = cv2.imdecode(arr, flag)
    return img if img is not None else np.zeros((200, 420, 3), dtype=np.uint8)


def _bgr_to_b64(img: np.ndarray) -> str:
    ok, buf = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return base64.b64encode(buf).decode('utf-8') if ok else ''


def _out_size(params, default_w=560, default_h=400, inputs=None):
    dpi   = max(72, int(params.get('out_dpi', 100)))
    out_w = int(params.get('out_w', 0))
    out_h = int(params.get('out_h', 0))
    if out_w > 0 and out_h > 0:
        return out_w / dpi, out_h / dpi, dpi
    s    = inputs.get('img_size') if inputs else None
    ui_w = int(s[0]) if isinstance(s, (list, tuple)) and len(s) >= 2 else default_w
    ui_h = int(s[1]) if isinstance(s, (list, tuple)) and len(s) >= 2 else default_h
    return ui_w / dpi, ui_h / dpi, dpi


def _split_cols(s):
    return [c.strip() for c in str(s or '').split(',') if c.strip()]


def _numeric_cols(df):
    return [c for c in df.columns if df[c].dtype.kind in 'biufc']


def _resolve_y_cols(df, y_str):
    """Return requested numeric Y columns, or all numeric if blank/invalid."""
    num = _numeric_cols(df)
    req = [c for c in _split_cols(y_str) if c in df.columns and df[c].dtype.kind in 'biufc']
    return req if req else num


def _as_columns(v):
    """Coerce a 'list' input into a list of 1D float arrays (one per series).

    Accepts ndarray (1D or 2D), pandas Series/DataFrame, list of numbers, or
    list of lists. Returns [] if it cannot be made numeric.
    """
    if v is None:
        return []
    # pandas Series / DataFrame
    if hasattr(v, 'values') and hasattr(v, 'ndim'):
        v = v.values
    arr = np.asarray(v, dtype=object)
    try:
        arr = arr.astype(float)
    except (ValueError, TypeError):
        return []
    if arr.ndim == 1:
        return [arr]
    if arr.ndim == 2:
        # treat the smaller axis as the number of series
        return [arr[:, j] for j in range(arr.shape[1])] if arr.shape[0] >= arr.shape[1] else [arr[i] for i in range(arr.shape[0])]
    return []


def _df_from_xy(x_in, y_in):
    """Build a DataFrame + (x_col, y_cols) from raw x/y list inputs. y required."""
    import pandas as pd
    y_series = _as_columns(y_in)
    if not y_series:
        return None, None, None
    n = min(len(s) for s in y_series)
    y_series = [s[:n] for s in y_series]
    data, y_cols = {}, []
    for i, s in enumerate(y_series):
        col = 'y' if len(y_series) == 1 else f'y{i + 1}'
        data[col] = s
        y_cols.append(col)
    x_cols = _as_columns(x_in)
    x_col = None
    if x_cols:
        data['x'] = x_cols[0][:n]
        x_col = 'x'
    return pd.DataFrame(data), x_col, y_cols


@vision_node(
    type_id='df_plot',
    label='DataFrame Plot',
    category='DataFrame',
    icon='ChartLine',
    description=(
        "Generic DataFrame chart. One node, many chart types (line, bar, scatter, "
        "histogram, box, area, pie, 2D density heatmap, categorical matrix heatmap, "
        "bipartite flow) with styling options. Renders in the node body and outputs an image. "
        "Either connect a DataFrame + pick X/Y column names, or wire raw X/Y arrays "
        "directly. For Bar/Pie frequency counts on a category column, set Y columns to '__count__'."
    ),
    inputs=[
        {'id': 'table',    'color': 'data', 'label': 'DataFrame'},
        {'id': 'x',        'color': 'list', 'label': 'X values'},
        {'id': 'y',        'color': 'list', 'label': 'Y values'},
        {'id': 'img_size', 'color': 'list', 'label': 'Img Size'},
    ],
    outputs=[
        {'id': 'main',    'color': 'image', 'label': 'Plot'},
        {'id': 'df_meta', 'color': 'dict',  'label': 'Columns'},
    ],
    params=[
        {'id': 'chart_type', 'label': 'Chart type', 'type': 'enum', 'options': _CHART_TYPES, 'default': 0},
        {'id': 'x_col',      'label': 'X column (category / axis / labels)', 'type': 'string', 'default': '', 'hints': 'df_columns'},
        {'id': 'y_cols',     'label': 'Y columns (comma-separated, or __count__)', 'type': 'string', 'default': '', 'hints': 'df_columns'},
        {'id': 'y_categories', 'label': 'Fixed Y categories (comma-sep, optional)', 'type': 'string', 'default': ''},
        {'id': 'hue_col',    'label': 'Color by (hue)', 'type': 'string', 'default': '', 'hints': 'df_columns',
         'show_if': {'param': 'chart_type', 'value': 2}},
        {'id': 'bins',       'label': 'Bins', 'type': 'int', 'default': 30, 'min': 5, 'max': 200,
         'show_if': {'param': 'chart_type', 'value': 3}},
        {'id': 'grid_bins',  'label': '2D Grid Bins', 'type': 'int', 'default': 32, 'min': 8, 'max': 200,
         'show_if': {'param': 'chart_type', 'value': 7}},
        {'id': 'smooth_sigma', 'label': 'Smoothing (px)', 'type': 'float', 'default': 1.5, 'min': 0.0, 'max': 10.0, 'step': 0.5,
         'show_if': {'param': 'chart_type', 'value': 7}},
        {'id': 'matrix_norm', 'label': 'Matrix Values', 'type': 'enum',
         'options': ['Count', 'Row %', 'Col %', 'Total %'], 'default': 0,
         'show_if': {'param': 'chart_type', 'value': 8}},
        {'id': 'matrix_annot', 'label': 'Show Cell Values', 'type': 'bool', 'default': True,
         'show_if': {'param': 'chart_type', 'value': 8}},
        {'id': 'horizontal', 'label': 'Horizontal bars', 'type': 'bool', 'default': False,
         'show_if': {'param': 'chart_type', 'value': 1}},
        {'id': 'stacked',    'label': 'Stacked', 'type': 'bool', 'default': False,
         'show_if': {'param': 'chart_type', 'value': 1}},
        {'id': 'sort_x',     'label': 'Sort by X', 'type': 'bool', 'default': False},
        {'id': 'max_points', 'label': 'Max points (0=all)', 'type': 'int', 'default': 5000, 'min': 0, 'max': 100000},
        {'id': '_sec_appearance', 'label': 'Appearance', 'type': 'section'},
        {'id': 'colormap',   'label': 'Colormap', 'type': 'enum', 'options': _CLABELS, 'default': 0},
        {'id': 'alpha',      'label': 'Opacity', 'type': 'float', 'default': 0.85, 'min': 0.1, 'max': 1.0, 'step': 0.05},
        {'id': 'marker_size','label': 'Marker / line size', 'type': 'int', 'default': 40, 'min': 1, 'max': 250},
        {'id': 'title',      'label': 'Title', 'type': 'string', 'default': ''},
        {'id': 'grid',       'label': 'Grid', 'type': 'bool', 'default': True},
        {'id': 'legend',     'label': 'Legend', 'type': 'bool', 'default': True},
        {'id': 'x_log',      'label': 'Log X', 'type': 'bool', 'default': False},
        {'id': 'y_log',      'label': 'Log Y', 'type': 'bool', 'default': False},
        {'id': '_sec_export', 'label': 'Export', 'type': 'section'},
        {'id': 'export_bg',  'label': 'Background', 'type': 'enum', 'options': ['White', 'Transparent'], 'default': 0},
        {'id': 'out_dpi',    'label': 'DPI (100=screen, 300=pub)', 'type': 'int', 'default': 100, 'min': 72, 'max': 600},
        {'id': 'out_w',      'label': 'Width px (0 = node size)',  'type': 'int', 'default': 0, 'min': 0, 'max': 5000},
        {'id': 'out_h',      'label': 'Height px (0 = node size)', 'type': 'int', 'default': 0, 'min': 0, 'max': 5000},
    ],
    resizable=True,
    min_width=320,
    min_height=260,
)
class DataFramePlotNode(NodeProcessor):
    def process(self, inputs, params):
        if not self.ensure_packages(['matplotlib', 'pandas'], notif_id=_NOTIF_ID):
            return {}

        # Direct mode: raw x/y arrays wired in (e.g. columns from CSV Reader) take
        # precedence over a connected DataFrame + column-name params.
        xy_df, xy_x, xy_y = _df_from_xy(inputs.get('x'), inputs.get('y'))
        df = xy_df if xy_df is not None else inputs.get('table')
        if df is None or len(df) == 0:
            return {}

        mpl, plt = _get_mpl()

        chart   = _CHART_TYPES[int(params.get('chart_type', 0))]
        x_col   = str(params.get('x_col', '')).strip()
        hue_col = str(params.get('hue_col', '')).strip()
        bins    = int(params.get('bins', 30))
        horiz   = bool(params.get('horizontal', False))
        stacked = bool(params.get('stacked', False))
        sort_x  = bool(params.get('sort_x', False))
        max_pts = int(params.get('max_points', 5000))
        cmap    = _CMAPS[int(params.get('colormap', 0))]
        alpha   = float(params.get('alpha', 0.85))
        msize   = int(params.get('marker_size', 40))
        title   = str(params.get('title', '')).strip()
        grid    = bool(params.get('grid', True))
        legend  = bool(params.get('legend', True))
        x_log   = bool(params.get('x_log', False))
        y_log   = bool(params.get('y_log', False))
        fig_w, fig_h, dpi = _out_size(params, inputs=inputs)

        df_meta = {
            'shape': list(df.shape),
            'columns': [str(c) for c in df.columns],
            'numeric': _numeric_cols(df),
            'chart': chart,
        }

        # Direct x/y inputs override the string column params.
        if xy_df is not None:
            x_col = xy_x or ''

        work = df
        if sort_x and x_col and x_col in df.columns:
            work = df.sort_values(x_col)
        if max_pts and len(work) > max_pts:
            work = work.iloc[:: max(1, len(work) // max_pts)]

        y_cols_raw = str(params.get('y_cols', '')).strip()
        if chart in ('Heatmap (Matrix)', 'Bipartite Flow'):
            req_y = [c for c in _split_cols(y_cols_raw) if c in work.columns]
            y_cols = req_y if req_y else [c for c in work.columns if c != x_col][:1]
        elif chart in ('Bar', 'Pie') and x_col and x_col in work.columns and (
            y_cols_raw == '__count__' or (not y_cols_raw and not _numeric_cols(work))
        ):
            vc = work[x_col].dropna().astype(str).value_counts()
            work = vc.rename_axis(x_col).reset_index(name='count')
            y_cols = ['count']
        else:
            y_cols = xy_y if xy_df is not None else _resolve_y_cols(work, y_cols_raw)

        cmap_obj = mpl.colormaps[cmap]
        x = work[x_col] if (x_col and x_col in work.columns) else None

        draw_kw = dict(chart=chart, work=work, x=x, x_col=x_col, y_cols=y_cols,
                       hue_col=hue_col, bins=bins, horiz=horiz, stacked=stacked,
                       cmap=cmap, cmap_obj=cmap_obj, alpha=alpha, msize=msize,
                       title=title, grid=grid, legend=legend, x_log=x_log, y_log=y_log,
                       grid_bins=int(params.get('grid_bins', 32)),
                       smooth_sigma=float(params.get('smooth_sigma', 1.5)),
                       matrix_norm=int(params.get('matrix_norm', 0)),
                       matrix_annot=bool(params.get('matrix_annot', True)),
                       y_categories=_split_cols(params.get('y_categories', '')))

        def render(bg, transparent):
            with plt.rc_context(_style_rc(bg)):
                fig, ax = plt.subplots(figsize=(fig_w, fig_h))
                self._draw(ax, **draw_kw)
                fig.tight_layout()
                out = _fig_to_img(fig, dpi, transparent=transparent)
                plt.close(fig)
            return out

        try:
            # In-node preview blends with the node body; export uses white/transparent.
            preview_img = render('node', transparent=False)
            transparent = int(params.get('export_bg', 0)) == 1
            main_img = render('transparent' if transparent else 'white', transparent=transparent)
        except Exception as e:
            send_notification(f"DataFrame Plot: {e}", level='warning', notif_id=_NOTIF_ID)
            return {'df_meta': df_meta}

        return {'main': main_img, 'preview': _bgr_to_b64(preview_img), 'df_meta': df_meta}

    # ── draw dispatch ──────────────────────────────────────────────────────────
    def _draw(self, ax, chart, work, x, x_col, y_cols, hue_col, bins, horiz, stacked,
              cmap, cmap_obj, alpha, msize, title, grid, legend, x_log, y_log,
              grid_bins=32, smooth_sigma=1.5, matrix_norm=0, matrix_annot=True,
              y_categories=None):
        if chart == 'Scatter':
            self._scatter(ax, work, x_col, y_cols, hue_col, cmap, cmap_obj, alpha, msize)
        elif chart == 'Histogram':
            self._histogram(ax, work, y_cols, bins, alpha, cmap_obj)
        elif chart == 'Box':
            self._box(ax, work, y_cols, cmap_obj)
        elif chart == 'Pie':
            self._pie(ax, work, x_col, y_cols, cmap_obj)
            legend = False
        elif chart == 'Bar':
            self._bar(ax, work, x, y_cols, horiz, stacked, alpha, cmap_obj)
        elif chart == 'Heatmap (2D)':
            self._heatmap_2d(ax, work, x_col, y_cols, grid_bins, smooth_sigma, cmap_obj, alpha)
        elif chart == 'Heatmap (Matrix)':
            self._heatmap_matrix(ax, work, x_col, y_cols, matrix_norm, matrix_annot, cmap_obj, alpha, y_categories)
            grid = False
        elif chart == 'Bipartite Flow':
            self._bipartite(ax, work, x_col, y_cols, cmap_obj, alpha, y_categories)
            legend = False
        else:  # Line / Area
            self._line(ax, work, x, y_cols, alpha, msize, cmap_obj, fill=(chart == 'Area'))

        if chart not in ('Pie', 'Bipartite Flow'):
            if x_log:
                ax.set_xscale('log')
            if y_log:
                ax.set_yscale('log')
            ax.grid(grid)
            if x_col and chart not in ('Histogram', 'Box'):
                ax.set_xlabel(x_col)
            # Line / Area / Bar carry labelled artists; others add their own legend.
            if legend and chart in ('Line', 'Area', 'Bar') and len(y_cols) > 1:
                ax.legend(fontsize=7, framealpha=0.4, loc='best')

        ax.set_title(title or f'{chart} chart', fontsize=10)

    # ── chart renderers ────────────────────────────────────────────────────────
    def _colors(self, cmap_obj, n):
        return cmap_obj(np.linspace(0, 1, max(1, n)))

    def _line(self, ax, work, x, y_cols, alpha, msize, cmap_obj, fill=False):
        colors = self._colors(cmap_obj, len(y_cols))
        xs = x.values if x is not None else np.arange(len(work))
        lw = max(1.0, msize / 20.0)
        for col, color in zip(y_cols, colors):
            ax.plot(xs, work[col].values, color=color, alpha=alpha, linewidth=lw, label=str(col))
            if fill:
                ax.fill_between(xs, work[col].values, alpha=alpha * 0.35, color=color)

    def _bar(self, ax, work, x, y_cols, horiz, stacked, alpha, cmap_obj):
        colors = self._colors(cmap_obj, len(y_cols))
        labels = [str(v) for v in (x.values if x is not None else np.arange(len(work)))]
        idx = np.arange(len(work))
        n = len(y_cols)
        bottom = np.zeros(len(work))
        width = 0.8 if stacked else 0.8 / max(1, n)
        for i, (col, color) in enumerate(zip(y_cols, colors)):
            vals = work[col].values.astype(float)
            if stacked:
                if horiz:
                    ax.barh(idx, vals, left=bottom, color=color, alpha=alpha, label=str(col))
                else:
                    ax.bar(idx, vals, bottom=bottom, color=color, alpha=alpha, label=str(col))
                bottom = bottom + vals
            else:
                off = (i - (n - 1) / 2) * width
                if horiz:
                    ax.barh(idx + off, vals, height=width, color=color, alpha=alpha, label=str(col))
                else:
                    ax.bar(idx + off, vals, width=width, color=color, alpha=alpha, label=str(col))
        if horiz:
            ax.set_yticks(idx)
            ax.set_yticklabels(labels, fontsize=7)
        else:
            ax.set_xticks(idx)
            ax.set_xticklabels(labels, fontsize=7, rotation=45, ha='right')

    def _scatter(self, ax, work, x_col, y_cols, hue_col, cmap, cmap_obj, alpha, msize):
        if not x_col or x_col not in work.columns or not y_cols:
            raise ValueError('Scatter needs X column + ≥1 Y column')
        y_col = y_cols[0]
        hue = work[hue_col] if (hue_col and hue_col in work.columns) else None
        if hue is not None and hue.dtype.kind in 'ifc' and hue.nunique(dropna=True) > _MAX_HUE_CLASSES:
            # Continuous hue: colormap + colorbar. Enumerating one class per value
            # would cap the plot at 20 of them and hide the rest of the points.
            sc = ax.scatter(work[x_col], work[y_col], c=hue.astype(float), cmap=cmap,
                            alpha=alpha, s=msize, edgecolors='none')
            cb = ax.figure.colorbar(sc, ax=ax, pad=0.01, fraction=0.03)
            cb.set_label(hue_col, fontsize=7)
        elif hue is not None:
            classes = list(hue.dropna().unique())
            colors = self._colors(cmap_obj, len(classes))
            for cls, color in zip(classes, colors):
                m = hue == cls
                ax.scatter(work[x_col][m], work[y_col][m], color=color, alpha=alpha,
                           s=msize, edgecolors='none', label=str(cls))
            if len(classes) <= _MAX_HUE_CLASSES:
                ax.legend(fontsize=7, framealpha=0.4, title=hue_col, title_fontsize=7)
        else:
            ax.scatter(work[x_col], work[y_col], c=np.arange(len(work)), cmap=cmap,
                       alpha=alpha, s=msize, edgecolors='none')
        ax.set_ylabel(y_col)

    def _histogram(self, ax, work, y_cols, bins, alpha, cmap_obj):
        colors = self._colors(cmap_obj, len(y_cols))
        for col, color in zip(y_cols, colors):
            ax.hist(work[col].dropna().values, bins=bins, alpha=alpha, color=color,
                    edgecolor='none', label=str(col))
        ax.set_ylabel('Count')
        if len(y_cols) > 1:
            ax.legend(fontsize=7, framealpha=0.4)

    def _box(self, ax, work, y_cols, cmap_obj):
        # Median colour comes from rc 'boxplot.medianprops.color' (set per theme).
        data = [work[c].dropna().values for c in y_cols]
        bp = ax.boxplot(data, labels=[str(c) for c in y_cols], patch_artist=True)
        colors = self._colors(cmap_obj, len(y_cols))
        for patch, color in zip(bp['boxes'], colors):
            patch.set_facecolor(color)
            patch.set_alpha(0.7)

    def _pie(self, ax, work, x_col, y_cols, cmap_obj):
        if not y_cols:
            raise ValueError('Pie needs a Y column')
        import matplotlib
        tc = matplotlib.rcParams['text.color']  # active theme text colour
        vals = work[y_cols[0]].values.astype(float)
        vals = np.abs(vals)
        labels = [str(v) for v in work[x_col].values] if (x_col and x_col in work.columns) else None
        colors = self._colors(cmap_obj, len(vals))
        ax.pie(vals, labels=labels, colors=colors, autopct='%1.1f%%',
               textprops={'fontsize': 7, 'color': tc})
        ax.set_aspect('equal')

    def _heatmap_2d(self, ax, work, x_col, y_cols, grid_bins, smooth_sigma, cmap_obj, alpha):
        num = _numeric_cols(work)
        xc = x_col if (x_col and x_col in work.columns and work[x_col].dtype.kind in 'biufc') else (num[0] if num else None)
        yc = y_cols[0] if y_cols else (num[1] if len(num) > 1 else None)
        if not xc or not yc:
            raise ValueError('Heatmap (2D) needs 2 numeric columns (X and Y)')
        valid = work[[xc, yc]].dropna()
        if valid.empty:
            raise ValueError('Heatmap (2D): no valid numeric rows')
        xv = valid[xc].astype(float).values
        yv = valid[yc].astype(float).values
        bins = max(4, int(grid_bins))
        hist, xedges, yedges = np.histogram2d(xv, yv, bins=bins)
        grid_val = hist.T.astype(np.float32)
        if smooth_sigma > 0:
            ksize = int(max(3, round(smooth_sigma * 4) | 1))
            grid_val = cv2.GaussianBlur(grid_val, (ksize, ksize), smooth_sigma)
        im = ax.imshow(
            grid_val,
            origin='lower',
            aspect='auto',
            extent=[xedges[0], xedges[-1], yedges[0], yedges[-1]],
            cmap=cmap_obj,
            alpha=alpha,
        )
        cb = ax.figure.colorbar(im, ax=ax, pad=0.02, fraction=0.04)
        cb.set_label('Density' if smooth_sigma > 0 else 'Count', fontsize=8)
        ax.set_xlabel(xc)
        ax.set_ylabel(yc)

    def _heatmap_matrix(self, ax, work, x_col, y_cols, matrix_norm, matrix_annot, cmap_obj, alpha, y_categories=None):
        import pandas as pd
        xc = x_col if (x_col and x_col in work.columns) else (work.columns[0] if len(work.columns) > 0 else None)
        yc = y_cols[0] if (y_cols and y_cols[0] in work.columns) else (work.columns[1] if len(work.columns) > 1 else None)
        if not xc or not yc:
            raise ValueError('Heatmap (Matrix) needs X and Y columns')
        sub = work[[xc, yc]].dropna()
        if sub.empty:
            raise ValueError('Heatmap (Matrix): no valid rows')
        ct = pd.crosstab(sub[yc].astype(str), sub[xc].astype(str))
        if y_categories:
            ordered_y = list(dict.fromkeys(list(y_categories) + [str(r) for r in ct.index]))
            ct = ct.reindex(ordered_y, fill_value=0)
        mat = ct.values.astype(float)
        unit_label = 'Count'
        if matrix_norm == 1:
            rs = mat.sum(axis=1, keepdims=True)
            mat = np.divide(mat, rs, out=np.zeros_like(mat), where=rs > 0) * 100.0
            unit_label = 'Row %'
        elif matrix_norm == 2:
            cs = mat.sum(axis=0, keepdims=True)
            mat = np.divide(mat, cs, out=np.zeros_like(mat), where=cs > 0) * 100.0
            unit_label = 'Col %'
        elif matrix_norm == 3:
            tot = mat.sum()
            mat = (mat / tot * 100.0) if tot > 0 else mat
            unit_label = 'Total %'

        im = ax.imshow(mat, cmap=cmap_obj, aspect='auto', alpha=alpha)
        cb = ax.figure.colorbar(im, ax=ax, pad=0.02, fraction=0.04)
        cb.set_label(unit_label, fontsize=8)

        nx, ny = len(ct.columns), len(ct.index)
        ax.set_xticks(range(nx))
        ax.set_xticklabels([str(c) for c in ct.columns], rotation=35, ha='right', fontsize=8)
        ax.set_yticks(range(ny))
        ax.set_yticklabels([str(r) for r in ct.index], fontsize=8)
        ax.set_xlabel(xc)
        ax.set_ylabel(yc)

        if matrix_annot:
            vmax = float(mat.max()) if mat.size else 1.0
            vmin = float(mat.min()) if mat.size else 0.0
            span = (vmax - vmin) if vmax != vmin else 1.0
            for i in range(ny):
                for j in range(nx):
                    val = mat[i, j]
                    r, g, b, _ = cmap_obj((val - vmin) / span)
                    lum = 0.299 * r + 0.587 * g + 0.114 * b
                    txt_col = '#111111' if lum > 0.55 else '#f5f5f5'
                    txt = f'{int(round(val))}' if matrix_norm == 0 else f'{val:.1f}%'
                    ax.text(j, i, txt, ha='center', va='center', fontsize=7, color=txt_col)

    def _bipartite(self, ax, work, x_col, y_cols, cmap_obj, alpha, y_categories=None):
        """Draw a bipartite flow between all Y categories (left) and X categories (right),
        highlighting the majority Y category for each X category."""
        import matplotlib
        from matplotlib.path import Path
        import matplotlib.patches as patches
        import pandas as pd

        xc = x_col if (x_col and x_col in work.columns) else (work.columns[0] if len(work.columns) > 0 else None)
        yc = y_cols[0] if (y_cols and y_cols[0] in work.columns) else (work.columns[1] if len(work.columns) > 1 else None)
        if not xc or not yc:
            raise ValueError('Bipartite Flow needs X and Y columns')
        sub = work[[xc, yc]].dropna()
        if sub.empty:
            raise ValueError('Bipartite Flow: no valid rows')

        ct = pd.crosstab(sub[yc].astype(str), sub[xc].astype(str))
        if y_categories:
            ordered_y = list(dict.fromkeys(list(y_categories) + [str(r) for r in ct.index]))
            ct = ct.reindex(ordered_y, fill_value=0)

        y_labels = [str(r) for r in ct.index]
        x_labels = [str(c) for c in ct.columns]
        ny, nx = len(y_labels), len(x_labels)

        tc = matplotlib.rcParams['text.color']
        ec = matplotlib.rcParams['axes.edgecolor']
        fc = matplotlib.rcParams['axes.facecolor']

        y_pos = np.linspace(0.92, 0.08, ny) if ny > 1 else np.array([0.5])
        x_pos = np.linspace(0.88, 0.12, nx) if nx > 1 else np.array([0.5])
        x_colors = self._colors(cmap_obj, max(nx, 1))

        x_left, x_right = 0.28, 0.72

        # Draw curves first so node pills sit cleanly on top
        for j, x_lbl in enumerate(x_labels):
            col_counts = ct[x_lbl].values.astype(float)
            col_tot = col_counts.sum()
            if col_tot <= 0:
                continue
            max_cnt = col_counts.max()
            col_color = x_colors[j]

            for i in range(ny):
                cnt = col_counts[i]
                if cnt <= 0:
                    continue
                frac = cnt / col_tot
                is_maj = cnt == max_cnt
                y0, y1 = float(y_pos[i]), float(x_pos[j])
                verts = [
                    (x_left, y0),
                    (x_left + 0.18, y0),
                    (x_right - 0.18, y1),
                    (x_right, y1),
                ]
                codes = [Path.MOVETO, Path.CURVE4, Path.CURVE4, Path.CURVE4]
                lw = (2.2 + 4.0 * frac) if is_maj else (0.8 + 2.2 * frac)
                a_val = min(1.0, alpha) if is_maj else max(0.18, alpha * 0.30)
                patch = patches.PathPatch(
                    Path(verts, codes),
                    facecolor='none',
                    edgecolor=col_color if is_maj else ec,
                    lw=lw,
                    alpha=a_val,
                    zorder=3 if is_maj else 1,
                )
                ax.add_patch(patch)
                if is_maj:
                    mx = 0.62
                    my = (1 - mx) ** 3 * y0 + 3 * (1 - mx) ** 2 * mx * y0 + 3 * (1 - mx) * mx ** 2 * y1 + mx ** 3 * y1
                    ax.text(
                        mx, my, f'{frac * 100:.0f}%',
                        ha='center', va='center', fontsize=7, fontweight='bold',
                        color=tc,
                        bbox=dict(boxstyle='round,pad=0.18', facecolor=fc, edgecolor=col_color, lw=1.0),
                        zorder=5,
                    )

        # Left column: all Y categories (9 directions)
        row_totals = ct.sum(axis=1).values
        for i, y_lbl in enumerate(y_labels):
            has_data = row_totals[i] > 0
            ax.scatter([x_left], [y_pos[i]], s=42, color=tc if has_data else ec, alpha=0.9 if has_data else 0.4, zorder=4)
            ax.text(
                x_left - 0.02, y_pos[i], f'{y_lbl} ({int(row_totals[i])})',
                ha='right', va='center', fontsize=8,
                color=tc, alpha=1.0 if has_data else 0.45,
                fontweight='bold' if has_data else 'normal',
            )

        # Right column: X categories (discourse types) + majority direction tag
        for j, x_lbl in enumerate(x_labels):
            col_counts = ct[x_lbl].values
            col_tot = int(col_counts.sum())
            maj_idx = int(np.argmax(col_counts)) if col_tot > 0 else 0
            maj_lbl = y_labels[maj_idx] if col_tot > 0 else '—'
            ax.scatter([x_right], [x_pos[j]], s=54, color=x_colors[j], zorder=4)
            ax.text(
                x_right + 0.02, x_pos[j], f'{x_lbl} (n={col_tot})\n→ {maj_lbl}',
                ha='left', va='center', fontsize=8, fontweight='bold', color=tc,
            )

        ax.text(x_left - 0.02, 1.01, yc, ha='right', va='bottom', fontsize=8, fontweight='bold', color=tc)
        ax.text(x_right + 0.02, 1.01, xc, ha='left', va='bottom', fontsize=8, fontweight='bold', color=tc)
        ax.set_xlim(0.0, 1.0)
        ax.set_ylim(-0.04, 1.07)
        ax.axis('off')
