# Public case: two-pad shared compressor

Open demonstration case for Field Network. Inventories and prices are synthetic;
they do not contain operator confidential data.

## What it shows

Two pads share one compressor. Base capacity fits one pad’s peak gas but not
both. A facility project expands the compressor. Network-priced selection funds
both pads with the expansion when the expansion capital is economic.

## Reproduce

```bash
pip install -e ".[dev]"
field-network network --pads a,b
field-network network --pads a,b --expand
field-network optimize
field-network attribute
field-network tie-in
```

Hindcast CSVs for the fixed both-pads+expand plan:

* `reported_production.csv` — simple `period,oil_bbl,gas_mcf,water_bbl`
* `reported_production_rrc.csv` — synthetic RRC-shaped extract (`country`+`state`+cycle);
  not scraped RRC data (Texas RRC site policy limits commercial reuse)

```bash
field-network hindcast
field-network hindcast --format rrc --csv cases/public_two_pad/reported_production_rrc.csv
```

## License

This case directory is released under Apache-2.0 (see repo `LICENSE`).
