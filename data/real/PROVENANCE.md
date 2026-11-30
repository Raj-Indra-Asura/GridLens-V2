# Real-World Solar & Weather Datasets (`data/real/`)

All four CSV files in this directory contain **real historical hourly meteorological observations** downloaded directly from the [Open-Meteo Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api) (ERA5 reanalysis archive, licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)).

## Downloaded Files (June 1–14, 2024 · 336 Hours Each · UTC)

| File | Location | Coordinates | Peak GHI (W/m²) | Mean Cloud Cover | Climate Regime |
| :--- | :--- | :--- | :---: | :---: | :--- |
| `open_meteo_san_francisco_ca_2024_06.csv` | San Francisco, CA | 37.7749, -122.4194 | 988.0 | 27.5% | Coastal marine-layer / cloud-shock variability |
| `open_meteo_austin_tx_2024_06.csv` | Austin, TX | 30.2672, -97.7431 | 973.0 | 38.6% | High-irradiance / high-temperature PV derating |
| `open_meteo_dhaka_bd_2024_06.csv` | Dhaka, Bangladesh | 23.8103, 90.4125 | 870.0 | 71.4% | Subtropical monsoon / abrupt heavy cloud transients |
| `open_meteo_berlin_de_2024_06.csv` | Berlin, Germany | 52.5200, 13.4050 | 835.0 | 56.7% | Northern European intermittent irradiance |

## Physical Conversion Formula

Each CSV stores raw `shortwave_radiation_wm2` (preceding-hour mean Global Horizontal Irradiance in $\text{W/m}^2$), `temperature_2m_c` ($^\circ\text{C}$), `cloud_cover_pct` ($\%$), and derived `solar_potential_kwh_per_kwp`:

$$\text{solar\_potential\_kwh\_per\_kwp} = \frac{\text{GHI}_{\text{W/m}^2}}{1000} \times \max\!\Big(0.75,\; 1 - 0.004 \cdot \max(0, T_{2\text{m}} - 25)\Big)$$

This matches Standard Test Conditions ($1000\text{ W/m}^2$, $25^\circ\text{C}$) with a crystalline-silicon temperature coefficient of $-0.4\%/^\circ\text{C}$.

## Exact Source Endpoint

- Endpoint: `https://archive-api.open-meteo.com/v1/archive`
- Parameters: `hourly=shortwave_radiation,temperature_2m,cloud_cover&start_date=2024-06-01&end_date=2024-06-14&timezone=UTC`
- Full per-file query URLs are recorded in `data/real/metadata.json`.
