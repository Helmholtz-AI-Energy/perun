"""Unit module."""

import dataclasses
import enum
import logging
from typing import Any, Self

import numpy as np
import numpy.typing as npt

log = logging.getLogger(__name__)

Number = int | float | np.integer | np.floating


class Unit(enum.StrEnum):
    """Unit enum."""

    JOULE = "J"
    WATT = "W"
    BYTE = "B"
    BYTES_PER_SECOND = "B/s"
    SECOND = "s"
    PERCENT = "%"
    SCALAR = ""
    GRAM = "g"
    HZ = "Hz"
    CELSIUS = "°C"
    VOLT = "V"
    AMPERE = "A"

    @property
    def symbol(self) -> str:
        """Symbol associated with Unit.

        Returns
        -------
        str
            Unit symbol string.
        """
        return self.value


_mag_symbols: dict[str, str] = {
    "PICO": "p",
    "NANO": "n",
    "MICRO": "µ",
    "MILLI": "m",
    "ONE": "",
    "KILO": "k",
    "MEGA": "M",
    "GIGA": "G",
    "TERA": "T",
}


class Magnitude(float, enum.Enum):
    """Magnitude prefix enum."""

    PICO = 1e-12
    NANO = 1e-9
    MICRO = 1e-6
    MILLI = 1e-3
    ONE = 1
    KILO = 1e3
    MEGA = 1e6
    GIGA = 1e9
    TERA = 1e12

    @classmethod
    def from_symbol(cls, symbol: str) -> Self:
        """Create a Magniture objet from a magnigure symbol.

        Parameters
        ----------
        symbol : str
            Magnigure symbol string.

        Returns
        -------
        _type_
            Magniture Enum object.

        Raises
        ------
        ValueError
            If an invalid symbol is given.
        """
        for key, value in _mag_symbols.items():
            if value == symbol:
                return cls[key]
        msg = f"Magnitude symbol {symbol} does not exist."
        log.error(msg)
        raise ValueError(msg)

    @property
    def symbol(self) -> str:
        """Symbol associated with magnitude prefix.

        Returns
        -------
        str
            String symbol.
        """
        return _mag_symbols[self.name]

    def __str__(self) -> str:
        """Convert object to string."""
        return self.symbol


@dataclasses.dataclass
class MetricMetaData:
    """Collects a metric metadata."""

    unit: Unit
    mag: Magnitude
    dtype: npt.DTypeLike
    min: Number
    max: Number
    fill: Number

    @classmethod
    def from_dict(cls, md_dict: dict[str, Any]) -> Self:
        """Create MetricMetadata from a dictionary.

        Parameters
        ----------
        md_dict : dict[str, Any]
            Metric metadata dictionary.

        Returns
        -------
        MetricMetaData
            Metric metadata object.
        """
        dtype = np.dtype(md_dict["dtype"])
        return cls(
            Unit(md_dict["unit"]),
            Magnitude(md_dict["mag"]),
            dtype,
            dtype.type(md_dict["min"]),
            dtype.type(md_dict["max"]),
            dtype.type(md_dict["fill"]),
        )

    def copy(self) -> Self:
        """Copy MetricMetaData object.

        Returns
        -------
        _type_
            Copy of object.
        """
        return type(self)(
            Unit(self.unit.value),
            Magnitude(self.mag.value),
            self.dtype,
            self.min,
            self.max,
            self.fill,
        )
