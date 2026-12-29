"""The exception both numeric vocabularies raise: `properties` and `substrate`."""


class PropertyViolation(AssertionError):
    """A declared property did not hold for a concrete input."""

    # pytest prints this name in a numeric verdict's evidence, and it is the public import path.
    __module__ = "cca_checks.properties"

    def __init__(self, prop: str, inputs, observed, required: str):
        super().__init__(
            f"PROPERTY {prop} violated | inputs={inputs!r} | "
            f"observed={observed!r} | required={required}"
        )
        self.prop = prop
        self.inputs = inputs
        self.observed = observed
        self.required = required
