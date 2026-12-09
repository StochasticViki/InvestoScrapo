import numpy as np
from features.return_distribution.stats import Stats


def generate_distribution_plot(returns, selected_dists):
    import plotly.graph_objects as go

    # Work entirely in percentage space so histogram and PDFs share the same scale
    returns_pct = np.asarray(returns, dtype=float) * 100
    stats_obj = Stats(returns_pct)

    fig = go.Figure()

    # Empirical histogram
    fig.add_trace(go.Histogram(
        x=returns_pct,
        name="Empirical",
        opacity=0.6,
        histnorm='probability density',
        marker_color='lightblue'
    ))

    # Sorted x-axis for smooth curves
    sort_idx = np.argsort(returns_pct)
    X_sorted_pct = returns_pct[sort_idx]

    dist_map = {
        "Normal Distribution":    (stats_obj.Normal,           'red',       "Normal"),
        "Cauchy Distribution":    (stats_obj.Cauchy,           'green',     "Cauchy"),
        "Laplace Distribution":   (stats_obj.Laplace,          'purple',    "Laplace"),
        "Generalized Normal":     (stats_obj.GeneralizedError, 'orange',    "Generalized Error"),
        "Hyperbolic Secant":      (stats_obj.HyperbolicSecant, 'brown',     "Hyperbolic Secant"),
        "Logistic Distribution":  (stats_obj.Logistic,         'yellow',    "Logistic"),
        "Student's t Distribution":(stats_obj.StudentT,        'pink',      "Student's t"),
        "Johnson's SU":           (stats_obj.JohnsonSU,        'lime',      "Johnson's SU"),
    }

    for distribution_type in (selected_dists or []):
        if distribution_type in dist_map:
            pdf_values, color, label = dist_map[distribution_type]
            pdf_sorted = np.asarray(pdf_values)[sort_idx]

            fig.add_trace(go.Scatter(
                x=X_sorted_pct,
                y=pdf_sorted,
                name=label,
                line=dict(width=3, color=color),
                mode='lines'
            ))

    fig.update_layout(
        title="Return Distribution",
        xaxis_title="Return (%)",
        yaxis_title="Density",
        showlegend=True,
        legend=dict(
            orientation="h",
            yanchor="top",
            y=-0.15,
            xanchor="center",
            x=0.5
        ),
        height=600,
        template="plotly_dark",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)"
    )

    return fig
