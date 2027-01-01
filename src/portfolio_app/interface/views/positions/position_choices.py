"""Explicit purchase destination for a selected holding."""

from portfolio_app.interface.shared.language import control_labels, tr
from portfolio_app.interface.shared.visible_choices import distinct_labels


def purchase_destination(controls, positions, category_names, identity):
    labels = {row.position_id: ' · '.join(filter(None, (row.account or tr('Unspecified account'),
              row.portfolio, category_names.get(getattr(row, 'bucket_id', ''), ''))))
              for row in positions.itertuples()}
    labels = distinct_labels(labels, show_key=True)
    choices = control_labels({'': tr('New account / holding')}, labels)
    return controls.selectbox(
        tr('Purchase destination'), [*labels, ''], index=0 if len(labels) == 1 else None,
        placeholder=tr('Choose a holding or a new account'), format_func=choices.__getitem__,
        key='position_edit_fields_destination_' + identity,
    )
