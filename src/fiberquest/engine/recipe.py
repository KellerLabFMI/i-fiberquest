"""The experiment recipe: how every experiment is recorded (specification 4.1).

One frame period holds, in this order: exposure, readout, laser pulse, and a
small margin. The recipe fixes all of them, so recordings stay comparable
and any protocol fits any recording.

The values live in the block `experiment_recipe` of the configuration file.
"""

from dataclasses import asdict, dataclass

from fiberquest.engine.camera import Setting

ROW_TIME_US_16_BIT = 20.56  # Prime 95B, measured on the rig (specification 3.4)


@dataclass
class Recipe:
    frame_rate_hz: float = 50.0
    exposure_ms: float = 11.0
    rows: int = 160
    columns: int = 400
    pulse_ms: float = 5.0  # laser pulse in the dark gap of each frame
    margin_ms: float = 0.5  # kept free for trigger delay and jitter

    @property
    def frame_ms(self):
        return 1000.0 / self.frame_rate_hz

    def readout_ms(self, row_time_us=ROW_TIME_US_16_BIT):
        return self.rows * row_time_us / 1000.0

    def spare_ms(self, row_time_us=ROW_TIME_US_16_BIT):
        """Time left in the frame period after exposure, readout, pulse and margin."""
        used = self.exposure_ms + self.readout_ms(row_time_us) + self.pulse_ms + self.margin_ms
        return self.frame_ms - used

    def longest_exposure_ms(self, row_time_us=ROW_TIME_US_16_BIT):
        return self.frame_ms - self.readout_ms(row_time_us) - self.pulse_ms - self.margin_ms

    def pulse_delay_ms(self, row_time_us=ROW_TIME_US_16_BIT):
        """Start of the laser pulse after the camera trigger: the sensor is dark from here."""
        return self.exposure_ms + self.readout_ms(row_time_us) + self.margin_ms / 2

    def check(self, row_time_us=ROW_TIME_US_16_BIT):
        """Raise ValueError with the reason if the recipe cannot be used."""
        if self.frame_rate_hz <= 0 or self.exposure_ms <= 0 or self.pulse_ms < 0:
            raise ValueError("Frame rate and exposure must be above 0.")
        if self.rows < 1 or self.columns < 1:
            raise ValueError("The recorded region needs at least one row and one column.")
        spare = self.spare_ms(row_time_us)
        if spare < 0:
            raise ValueError(
                f"The experiment recipe does not fit in one frame of {self.frame_ms:g} ms: "
                f"exposure {self.exposure_ms:g} ms + readout {self.readout_ms(row_time_us):.1f} ms "
                f"+ laser pulse {self.pulse_ms:g} ms + margin {self.margin_ms:g} ms is "
                f"{-spare:.1f} ms too long."
            )

    def summary(self):
        """One line for the left panel, for example "50 Hz, 11 ms, 160 x 400"."""
        return f"{self.frame_rate_hz:g} Hz, {self.exposure_ms:g} ms, {self.rows} x {self.columns}"


def recipe_from_values(values=None):
    """A recipe from the block of the configuration file. Missing values take the defaults."""
    recipe = Recipe()
    for name, default in asdict(recipe).items():
        if values and name in values:
            setattr(recipe, name, type(default)(values[name]))
    return recipe


def recipe_to_values(recipe):
    return asdict(recipe)


def list_recipe_settings(recipe):
    """The recipe as a list of Setting, for the settings window."""
    return [
        Setting("frame_rate_hz", "Frame rate", "float", recipe.frame_rate_hz, 1.0, 200.0, unit="Hz"),
        Setting("exposure_ms", "Exposure", "float", recipe.exposure_ms, 0.1, 1000.0, unit="ms"),
        Setting("rows", "Rows", "int", recipe.rows, 1, 1200, unit="px"),
        Setting("columns", "Columns", "int", recipe.columns, 1, 1200, unit="px"),
        Setting("pulse_ms", "Laser pulse", "float", recipe.pulse_ms, 0.0, 100.0, unit="ms"),
        Setting("margin_ms", "Margin", "float", recipe.margin_ms, 0.0, 10.0, unit="ms"),
    ]


def budget_text(recipe):
    """One line that shows how the frame period is used."""
    return (
        f"Exposure {recipe.exposure_ms:g} ms + readout {recipe.readout_ms():.1f} ms + "
        f"laser pulse {recipe.pulse_ms:g} ms + margin {recipe.margin_ms:g} ms = "
        f"{recipe.frame_ms - recipe.spare_ms():.1f} of {recipe.frame_ms:g} ms. "
        f"Longest exposure that fits: {recipe.longest_exposure_ms():.1f} ms."
    )


# Camera settings that the recipe decides. They are not shown on the Camera tab.
CAMERA_SETTINGS_OF_THE_RECIPE = ("exposure_ms", "frame_rate_hz", "roi_width", "roi_height")


def camera_values(recipe):
    """The recipe as camera settings {name: value}."""
    return {
        "exposure_ms": recipe.exposure_ms,
        "frame_rate_hz": recipe.frame_rate_hz,
        "roi_width": recipe.columns,
        "roi_height": recipe.rows,
    }
