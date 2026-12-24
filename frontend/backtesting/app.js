/* TradeX Backtest Review dashboard.
 *
 * Consumes the stable BacktestResult.to_dict() contract produced by
 * backtesting. The dashboard never computes or invents trading results; it
 * renders the engine payload and clearly marks undefined metrics.
 */
(function () {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const EM_DASH = "—";

  const state = {
    payload: null,
    source: "sample",
    riskGate: null,
    agentContext: null,
  };

  function $(id) {
    return document.getElementById(id);
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clear(node) {
    while (node && node.firstChild) node.removeChild(node.firstChild);
  }

  function isObject(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
  }

  function isNum(value) {
    return typeof value === "number" && Number.isFinite(value);
  }

  function fmtMoney(value, options) {
    if (!isNum(value)) return EM_DASH;
    const opts = options || {};
    const abs = Math.abs(value);
    const digits = opts.digits !== undefined ? opts.digits : abs >= 1000 ? 0 : 2;
    return new Intl.NumberFormat("en-US", {
      style: "currency",
      currency: "USD",
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    }).format(value);
  }

  function fmtSignedMoney(value) {
    if (!isNum(value)) return EM_DASH;
    const formatted = fmtMoney(Math.abs(value));
    if (value > 0) return "+" + formatted;
    if (value < 0) return "-" + formatted;
    return formatted;
  }

  function fmtPercent(value, digits) {
    if (!isNum(value)) return EM_DASH;
    const places = digits === undefined ? 2 : digits;
    return (value * 100).toFixed(places) + "%";
  }

  function fmtRatio(value) {
    if (!isNum(value)) return EM_DASH;
    return value.toFixed(2);
  }

  function fmtNumber(value, digits) {
    if (!isNum(value)) return EM_DASH;
    const places = digits === undefined ? 2 : digits;
    return new Intl.NumberFormat("en-US", {
      minimumFractionDigits: 0,
      maximumFractionDigits: places,
    }).format(value);
  }

  function fmtQuantity(value) {
    if (!isNum(value)) return EM_DASH;
    return new Intl.NumberFormat("en-US", {
      maximumFractionDigits: 6,
    }).format(value);
  }

  function fmtDateTime(value) {
    if (!value) return EM_DASH;
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return new Intl.DateTimeFormat("en-US", {
      timeZone: "UTC",
      year: "numeric",
      month: "short",
      day: "2-digit",
    }).format(date);
  }

  function fmtFullDateTime(value) {
    if (!value) return EM_DASH;
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return (
      new Intl.DateTimeFormat("en-US", {
        timeZone: "UTC",
        year: "numeric",
        month: "short",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      }).format(date) + " UTC"
    );
  }

  function fmtCompact(value) {
    if (!isNum(value)) return EM_DASH;
    return new Intl.NumberFormat("en-US", {
      notation: "compact",
      maximumFractionDigits: 1,
    }).format(value);
  }

  function directionClass(value) {
    if (!isNum(value)) return "neutral";
    if (value > 0) return "positive";
    if (value < 0) return "negative";
    return "neutral";
  }

  function titleCase(value) {
    if (value === null || value === undefined) return EM_DASH;
    return String(value)
      .replace(/[_-]+/g, " ")
      .replace(/\b\w/g, function (letter) {
        return letter.toUpperCase();
      });
  }

  function humanLabel(key) {
    const labels = {
      engine_version: "Engine version",
      validator_version: "Validator version",
      strategy_id: "Strategy",
      strategy_version: "Strategy version",
      strategy_class: "Strategy class",
      strategy_config: "Strategy config",
      symbol: "Symbol",
      execution_model: "Execution model",
      order_types: "Order types",
      long_only: "Long only",
      short_selling: "Short selling",
      partial_fills: "Partial fills",
      intrabar_paths: "Intrabar paths",
      commission: "Commission",
      slippage: "Slippage",
      spread: "Spread",
      total_slippage_definition: "Slippage definition",
      realized_pnl_convention: "Realized P&L convention",
      gap_policy: "Gap policy",
      gap_factor: "Gap factor",
      market_calendar: "Market calendar",
      timestamp_unit: "Timestamp unit",
      timestamp_precision: "Timestamp precision",
      max_open_orders_per_symbol: "Max open orders / symbol",
      cash_tolerance: "Cash tolerance",
      quantity_tolerance: "Quantity tolerance",
      bar_frequency: "Bar frequency",
      periods_per_year: "Periods per year",
      risk_free_rate_annual: "Risk-free rate (annual)",
      annualization_convention: "Annualization",
      risk_free_rate_convention: "Risk-free convention",
      max_drawdown_sign: "Max drawdown sign",
      total_pnl_definition: "Total P&L definition",
      realized_pnl_definition: "Realized P&L definition",
      total_costs_definition: "Total costs definition",
      bar_timestamp_convention: "Timestamp convention",
      data_sha256: "Data SHA-256",
      data_rows: "Data rows",
      data_start: "Data start",
      data_end: "Data end",
    };
    return labels[key] || titleCase(key);
  }

  function formatAssumptionValue(value) {
    if (value === null || value === undefined) return EM_DASH;
    if (typeof value === "boolean") return value ? "Yes" : "No";
    if (Array.isArray(value)) return value.length ? value.join(", ") : EM_DASH;
    if (isObject(value)) {
      return Object.keys(value)
        .sort()
        .filter(function (key) {
          return value[key] !== null && value[key] !== undefined && value[key] !== "";
        })
        .map(function (key) {
          return titleCase(key) + ": " + formatAssumptionValue(value[key]);
        })
        .join(" · ");
    }
    if (typeof value === "number") {
      return fmtNumber(value, 6);
    }
    return String(value);
  }

  function requireFinite(value, fallback) {
    return isNum(value) ? value : fallback;
  }

  function failValidation(message) {
    throw new Error(message);
  }

  function requireObject(value, path) {
    if (!isObject(value)) failValidation(path + " must be an object.");
  }

  function requireString(value, path) {
    if (typeof value !== "string" || !value.length) {
      failValidation(path + " must be a non-empty string.");
    }
  }

  function requireFiniteNumber(value, path) {
    if (!isNum(value)) failValidation(path + " must be a finite number.");
  }

  function requireNonNegativeNumber(value, path) {
    requireFiniteNumber(value, path);
    if (value < 0) failValidation(path + " must be non-negative.");
  }

  function requireIndex(value, path) {
    if (!Number.isInteger(value) || value < 0) {
      failValidation(path + " must be a non-negative integer.");
    }
  }

  function requireTimestamp(value, path) {
    requireString(value, path);
    if (Number.isNaN(new Date(value).getTime())) {
      failValidation(path + " must be a valid ISO timestamp.");
    }
  }

  function requireNullableFiniteNumber(value, path) {
    if (value !== null && value !== undefined && !isNum(value)) {
      failValidation(path + " must be a finite number or null.");
    }
  }

  function validateMetrics(metrics) {
    requireObject(metrics, "metrics");
    [
      "total_return",
      "annualized_return",
      "annualized_volatility",
      "sharpe_ratio",
      "max_drawdown",
      "win_rate",
      "profit_factor",
      "total_fees",
      "total_slippage",
      "risk_free_rate_annual",
    ].forEach(function (key) {
      if (key in metrics) requireNullableFiniteNumber(metrics[key], "metrics." + key);
    });
    if (!("trade_count" in metrics)) failValidation("metrics.trade_count is required.");
    requireIndex(metrics.trade_count, "metrics.trade_count");
    requireFiniteNumber(metrics.periods_per_year, "metrics.periods_per_year");
    if (metrics.periods_per_year <= 0) failValidation("metrics.periods_per_year must be positive.");
    if ("return_observations" in metrics) {
      requireIndex(metrics.return_observations, "metrics.return_observations");
    }
  }

  function validateEquityCurve(points) {
    let previousIndex = -1;
    let previousTime = null;
    points.forEach(function (point, index) {
      const path = "equity_curve[" + index + "]";
      requireObject(point, path);
      requireIndex(point.bar_index, path + ".bar_index");
      if (point.bar_index <= previousIndex) {
        failValidation("equity_curve bar_index values must be strictly increasing.");
      }
      previousIndex = point.bar_index;
      requireTimestamp(point.timestamp, path + ".timestamp");
      const time = new Date(point.timestamp).getTime();
      if (previousTime !== null && time <= previousTime) {
        failValidation("equity_curve timestamps must be strictly increasing.");
      }
      previousTime = time;
      requireFiniteNumber(point.cash, path + ".cash");
      requireFiniteNumber(point.market_value, path + ".market_value");
      requireFiniteNumber(point.equity, path + ".equity");
      if ("peak_equity" in point) requireFiniteNumber(point.peak_equity, path + ".peak_equity");
      requireNullableFiniteNumber(point.drawdown, path + ".drawdown");
    });
  }

  function validateTrades(trades) {
    trades.forEach(function (trade, index) {
      const path = "trades[" + index + "]";
      requireObject(trade, path);
      requireString(trade.trade_id, path + ".trade_id");
      requireString(trade.symbol, path + ".symbol");
      requireString(trade.direction, path + ".direction");
      requireTimestamp(trade.entry_timestamp, path + ".entry_timestamp");
      requireTimestamp(trade.exit_timestamp, path + ".exit_timestamp");
      requireNonNegativeNumber(trade.quantity, path + ".quantity");
      if (trade.quantity <= 0) failValidation(path + ".quantity must be positive.");
      requireFiniteNumber(trade.entry_price, path + ".entry_price");
      requireFiniteNumber(trade.exit_price, path + ".exit_price");
      requireFiniteNumber(trade.gross_pnl, path + ".gross_pnl");
      requireFiniteNumber(trade.net_pnl, path + ".net_pnl");
      requireNonNegativeNumber(trade.total_commissions, path + ".total_commissions");
      requireNonNegativeNumber(trade.slippage_cost, path + ".slippage_cost");
      if ("entry_commission" in trade) {
        requireNonNegativeNumber(trade.entry_commission, path + ".entry_commission");
      }
      if ("exit_commission" in trade) {
        requireNonNegativeNumber(trade.exit_commission, path + ".exit_commission");
      }
      if ("entry_bar_index" in trade) requireIndex(trade.entry_bar_index, path + ".entry_bar_index");
      if ("exit_bar_index" in trade) requireIndex(trade.exit_bar_index, path + ".exit_bar_index");
    });
  }

  function validateOrders(orders) {
    orders.forEach(function (order, index) {
      const path = "orders[" + index + "]";
      requireObject(order, path);
      requireString(order.order_id, path + ".order_id");
      requireString(order.symbol, path + ".symbol");
      if (order.side !== "buy" && order.side !== "sell") {
        failValidation(path + ".side must be 'buy' or 'sell'.");
      }
      requireString(order.order_type, path + ".order_type");
      requireNonNegativeNumber(order.quantity, path + ".quantity");
      requireIndex(order.signal_bar_index, path + ".signal_bar_index");
      requireIndex(order.eligible_bar_index, path + ".eligible_bar_index");
      if (order.eligible_bar_index < order.signal_bar_index) {
        failValidation(path + ".eligible_bar_index must not precede signal_bar_index.");
      }
      requireString(order.status, path + ".status");
      requireTimestamp(order.created_at, path + ".created_at");
      if ("submitted_at" in order && order.submitted_at !== null) {
        requireTimestamp(order.submitted_at, path + ".submitted_at");
      }
      requireNullableFiniteNumber(order.average_fill_price, path + ".average_fill_price");
      if ("filled_quantity" in order) {
        requireNonNegativeNumber(order.filled_quantity, path + ".filled_quantity");
      }
      if ("rejection_reason" in order && order.rejection_reason !== null) {
        requireString(order.rejection_reason, path + ".rejection_reason");
      }
      if ("signal_reason" in order && order.signal_reason !== null) {
        requireString(order.signal_reason, path + ".signal_reason");
      }
    });
  }

  function validateExecutions(executions) {
    executions.forEach(function (execution, index) {
      const path = "executions[" + index + "]";
      requireObject(execution, path);
      requireString(execution.execution_id, path + ".execution_id");
      requireString(execution.order_id, path + ".order_id");
      requireString(execution.symbol, path + ".symbol");
      if (execution.side !== "buy" && execution.side !== "sell") {
        failValidation(path + ".side must be 'buy' or 'sell'.");
      }
      requireIndex(execution.bar_index, path + ".bar_index");
      requireTimestamp(execution.timestamp, path + ".timestamp");
      requireNonNegativeNumber(execution.quantity, path + ".quantity");
      if (execution.quantity <= 0) failValidation(path + ".quantity must be positive.");
      requireFiniteNumber(execution.reference_price, path + ".reference_price");
      requireFiniteNumber(execution.execution_price, path + ".execution_price");
      requireNonNegativeNumber(execution.slippage_per_share, path + ".slippage_per_share");
      requireNonNegativeNumber(execution.notional, path + ".notional");
      requireNonNegativeNumber(execution.commission, path + ".commission");
      requireNonNegativeNumber(execution.slippage_cost, path + ".slippage_cost");
    });
  }

  function validateWarnings(warnings) {
    warnings.forEach(function (warning, index) {
      const path = "warnings[" + index + "]";
      requireObject(warning, path);
      requireString(warning.code, path + ".code");
      if (typeof warning.message !== "string") {
        failValidation(path + ".message must be a string.");
      }
      if (warning.bar_index !== null && warning.bar_index !== undefined) {
        requireIndex(warning.bar_index, path + ".bar_index");
      }
      if (warning.timestamp !== null && warning.timestamp !== undefined) {
        requireTimestamp(warning.timestamp, path + ".timestamp");
      }
      if (warning.context !== undefined) requireObject(warning.context, path + ".context");
    });
  }

  function validateOpenPositions(positions) {
    if (positions === undefined) return;
    if (!Array.isArray(positions)) failValidation("open_positions must be an array.");
    positions.forEach(function (position, index) {
      const path = "open_positions[" + index + "]";
      requireObject(position, path);
      requireString(position.symbol, path + ".symbol");
      requireNonNegativeNumber(position.quantity, path + ".quantity");
      if (position.quantity <= 0) failValidation(path + ".quantity must be positive.");
      requireFiniteNumber(position.average_entry_price, path + ".average_entry_price");
      requireFiniteNumber(position.market_price, path + ".market_price");
      requireFiniteNumber(position.unrealized_net_pnl, path + ".unrealized_net_pnl");
    });
  }

  function validateSnapshot(snapshot) {
    requireObject(snapshot, "data_snapshot");
    requireString(snapshot.symbol, "data_snapshot.symbol");
    requireIndex(snapshot.row_count, "data_snapshot.row_count");
    requireString(snapshot.sha256, "data_snapshot.sha256");
    requireTimestamp(snapshot.start_timestamp, "data_snapshot.start_timestamp");
    requireTimestamp(snapshot.end_timestamp, "data_snapshot.end_timestamp");
    requireString(snapshot.validator_version, "data_snapshot.validator_version");
    if (snapshot.bar_interval_seconds !== null && snapshot.bar_interval_seconds !== undefined) {
      requireNonNegativeNumber(
        snapshot.bar_interval_seconds,
        "data_snapshot.bar_interval_seconds"
      );
    }
    if (snapshot.gaps !== undefined && !Array.isArray(snapshot.gaps)) {
      failValidation("data_snapshot.gaps must be an array.");
    }
    if (snapshot.columns !== undefined) {
      if (!Array.isArray(snapshot.columns) || snapshot.columns.some(function (c) { return typeof c !== "string"; })) {
        failValidation("data_snapshot.columns must be an array of strings.");
      }
    }
  }

  function validatePayload(payload) {
    if (!isObject(payload)) {
      throw new Error("Result JSON must be an object matching BacktestResult.to_dict().");
    }
    const required = [
      "run_id",
      "strategy_id",
      "initial_capital",
      "final_equity",
      "equity_curve",
      "trades",
      "orders",
      "executions",
      "metrics",
      "assumptions",
      "warnings",
      "status",
      "data_snapshot",
    ];
    const missing = required.filter(function (key) {
      return !(key in payload);
    });
    if (missing.length) {
      throw new Error("Result JSON is missing required field(s): " + missing.join(", ") + ".");
    }
    requireString(payload.run_id, "run_id");
    requireString(payload.strategy_id, "strategy_id");
    requireString(payload.status, "status");
    if (!Array.isArray(payload.equity_curve)) {
      throw new Error("equity_curve must be an array.");
    }
    if (!Array.isArray(payload.trades)) throw new Error("trades must be an array.");
    if (!Array.isArray(payload.orders)) throw new Error("orders must be an array.");
    if (!Array.isArray(payload.executions)) throw new Error("executions must be an array.");
    if (!Array.isArray(payload.warnings)) throw new Error("warnings must be an array.");
    if (!isObject(payload.assumptions)) throw new Error("assumptions must be an object.");
    if (!isNum(payload.initial_capital) || !isNum(payload.final_equity)) {
      throw new Error("initial_capital and final_equity must be finite numbers.");
    }
    if (payload.initial_capital <= 0) {
      throw new Error("initial_capital must be positive.");
    }
    ["total_fees", "total_slippage", "total_pnl", "realized_pnl_gross", "realized_pnl_net", "total_costs", "total_return"].forEach(
      function (key) {
        if (key in payload) requireNullableFiniteNumber(payload[key], key);
      }
    );
    if ("total_fees" in payload) requireNonNegativeNumber(payload.total_fees, "total_fees");
    if ("total_slippage" in payload) requireNonNegativeNumber(payload.total_slippage, "total_slippage");
    if ("total_costs" in payload) requireNonNegativeNumber(payload.total_costs, "total_costs");
    validateMetrics(payload.metrics);
    validateEquityCurve(payload.equity_curve);
    validateTrades(payload.trades);
    validateOrders(payload.orders);
    validateExecutions(payload.executions);
    validateWarnings(payload.warnings);
    validateOpenPositions(payload.open_positions);
    validateSnapshot(payload.data_snapshot);
    return payload;
  }

  function renderHeader(payload) {
    const title = $("run-title");
    const meta = $("run-meta");
    const statusSlot = $("run-status");
    const footerRunId = $("footer-run-id");

    const symbol = (payload.assumptions && payload.assumptions.symbol) || EM_DASH;
    title.textContent = titleCase(payload.strategy_id) + " · " + symbol;

    const snapshot = payload.data_snapshot || {};
    const metaParts = [
      "Run " + payload.run_id,
      fmtDateTime(snapshot.start_timestamp) + " → " + fmtDateTime(snapshot.end_timestamp),
      (snapshot.row_count !== undefined ? snapshot.row_count : payload.equity_curve.length) + " bars",
    ];
    meta.textContent = metaParts.join(" · ");
    footerRunId.textContent = "Run ID: " + payload.run_id;

    clear(statusSlot);
    const statusValue = String(payload.status || "");
    const statusLabels = {
      completed: "Completed",
      completed_with_warnings: "Completed with warnings",
      failed: "Failed",
    };
    const statusClass =
      statusValue === "completed"
        ? "status-completed"
        : statusValue === "completed_with_warnings"
          ? "status-warning"
          : "status-failed";
    const badge = el(
      "span",
      "status-badge " + statusClass,
      statusLabels[statusValue] || titleCase(statusValue || "unknown")
    );
    const dot = el("span", "status-dot");
    dot.setAttribute("aria-hidden", "true");
    badge.prepend(dot);
    statusSlot.appendChild(badge);
  }

  function metricCard(label, value, sub, tone, note) {
    const card = el("article", "metric-card");
    if (tone) card.classList.add("tone-" + tone);
    const labelEl = el("p", "metric-label", label);
    const valueEl = el("p", "metric-value", value);
    if (note) valueEl.title = note;
    const subEl = el("p", "metric-sub", sub || "");
    card.appendChild(labelEl);
    card.appendChild(valueEl);
    card.appendChild(subEl);
    return card;
  }

  function renderMetrics(payload) {
    const host = $("metric-grid");
    clear(host);
    const metrics = payload.metrics;
    const initial = payload.initial_capital;
    const final = payload.final_equity;
    const hasTotalPnl = isNum(payload.total_pnl);
    const totalPnl = hasTotalPnl ? payload.total_pnl : final - initial;
    const totalPnlSub = hasTotalPnl
      ? fmtSignedMoney(totalPnl) + " total P&L (incl. open positions)"
      : fmtSignedMoney(totalPnl) + " equity change (incl. open positions)";
    const realizedNet = isNum(payload.realized_pnl_net)
      ? payload.realized_pnl_net
      : payload.trades.reduce(function (sum, trade) {
          return sum + requireFinite(trade.net_pnl, 0);
        }, 0);
    const realizedGross = isNum(payload.realized_pnl_gross)
      ? payload.realized_pnl_gross
      : payload.trades.reduce(function (sum, trade) {
          return sum + requireFinite(trade.gross_pnl, 0);
        }, 0);
    const fees = requireFinite(payload.total_fees, 0);
    const slippage = requireFinite(payload.total_slippage, 0);
    const cost = isNum(payload.total_costs) ? payload.total_costs : fees + slippage;

    const cards = [
      metricCard(
        "Final equity",
        fmtMoney(final),
        totalPnlSub,
        directionClass(totalPnl),
        "Total P&L = final equity - initial capital; includes unrealized open positions and fees"
      ),
      metricCard(
        "Total return",
        fmtPercent(metrics.total_return),
        isNum(metrics.annualized_return)
          ? fmtPercent(metrics.annualized_return) + " annualized"
          : "Annualized return not defined",
        directionClass(metrics.total_return),
        isNum(metrics.total_return) ? "" : "Not defined for this result"
      ),
      metricCard(
        "Max drawdown",
        fmtPercent(metrics.max_drawdown),
        "Peak-to-trough, negative decimal",
        isNum(metrics.max_drawdown) && metrics.max_drawdown < 0 ? "negative" : "neutral",
        isNum(metrics.max_drawdown) ? "" : "Not defined for this result"
      ),
      metricCard(
        "Sharpe ratio",
        fmtRatio(metrics.sharpe_ratio),
        isNum(metrics.annualized_volatility)
          ? fmtPercent(metrics.annualized_volatility) + " annualized volatility"
          : "Volatility not defined",
        isNum(metrics.sharpe_ratio) ? directionClass(metrics.sharpe_ratio) : "neutral",
        isNum(metrics.sharpe_ratio) ? "" : "Not defined for this result"
      ),
      metricCard(
        "Win rate",
        fmtPercent(metrics.win_rate),
        metrics.trade_count !== undefined
          ? metrics.trade_count + " closed trade" + (metrics.trade_count === 1 ? "" : "s")
          : "No closed trades",
        "neutral",
        isNum(metrics.win_rate) ? "" : "Not defined without closed trades"
      ),
      metricCard(
        "Profit factor",
        fmtRatio(metrics.profit_factor),
        isNum(metrics.profit_factor)
          ? "Gross wins / gross losses (net P&L)"
          : "Not defined for this trade set",
        isNum(metrics.profit_factor) ? (metrics.profit_factor >= 1 ? "positive" : "negative") : "neutral",
        isNum(metrics.profit_factor) ? "" : "Not defined for this trade set"
      ),
      metricCard(
        "Realized P&L (net)",
        fmtSignedMoney(realizedNet),
        "Closed trades · gross " + fmtSignedMoney(realizedGross),
        directionClass(realizedNet),
        "Closed-trade net P&L subtracts commissions only; slippage/spread is embedded in execution prices"
      ),
      metricCard(
        "Total costs",
        fmtMoney(cost),
        fmtMoney(fees) + " fees · " + fmtMoney(slippage) + " slippage",
        "neutral",
        "Total costs = fees + slippage/spread. Slippage/spread is embedded in execution prices and is not deducted a second time from realized net P&L."
      ),
      metricCard(
        "Closed trades",
        fmtNumber(metrics.trade_count, 0),
        payload.executions.length + " execution" + (payload.executions.length === 1 ? "" : "s"),
        "neutral"
      ),
    ];

    cards.forEach(function (card) {
      host.appendChild(card);
    });
  }

  function svgEl(tag, attrs) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        node.setAttribute(key, String(attrs[key]));
      });
    }
    return node;
  }

  function renderEquityChart(payload) {
    const host = $("equity-chart");
    clear(host);
    const points = payload.equity_curve;
    if (!points.length) {
      host.appendChild(el("p", "empty-state", "No equity observations in this result."));
      return;
    }

    const W = 780;
    const H = 350;
    const left = 66;
    const right = 22;
    const top = 18;
    const equityBottom = 214;
    const drawdownTop = 248;
    const drawdownBottom = 300;
    const axisY = 326;
    const width = W - left - right;

    const svg = svgEl("svg", {
      viewBox: "0 0 " + W + " " + H,
      role: "img",
      "aria-label":
        "Equity curve from " +
        fmtDateTime(points[0].timestamp) +
        " to " +
        fmtDateTime(points[points.length - 1].timestamp) +
        ", ending at " +
        fmtMoney(payload.final_equity) +
        ", with drawdown below.",
      class: "equity-svg",
      tabindex: "0",
    });

    const defs = svgEl("defs");
    const gradient = svgEl("linearGradient", {
      id: "equity-fill",
      x1: "0",
      y1: "0",
      x2: "0",
      y2: "1",
    });
    gradient.appendChild(svgEl("stop", { offset: "0%", "stop-color": "#2dd4bf", "stop-opacity": "0.26" }));
    gradient.appendChild(svgEl("stop", { offset: "100%", "stop-color": "#2dd4bf", "stop-opacity": "0.02" }));
    defs.appendChild(gradient);
    const ddGradient = svgEl("linearGradient", {
      id: "drawdown-fill",
      x1: "0",
      y1: "0",
      x2: "0",
      y2: "1",
    });
    ddGradient.appendChild(svgEl("stop", { offset: "0%", "stop-color": "#fb7185", "stop-opacity": "0.32" }));
    ddGradient.appendChild(svgEl("stop", { offset: "100%", "stop-color": "#fb7185", "stop-opacity": "0.04" }));
    defs.appendChild(ddGradient);
    svg.appendChild(defs);

    const n = points.length;
    // Position observations by real timestamp spacing, not evenly by array
    // index, so gaps and irregular bar intervals are visually honest.
    const times = points.map(function (point) {
      const value = new Date(point.timestamp).getTime();
      return Number.isFinite(value) ? value : null;
    });
    const hasTimeAxis =
      n > 1 &&
      times.every(function (value) {
        return value !== null;
      }) &&
      times[n - 1] > times[0];
    const timeOrigin = hasTimeAxis ? times[0] : 0;
    const timeSpan = hasTimeAxis ? times[n - 1] - times[0] : 1;
    const xPositions = points.map(function (_, index) {
      if (n === 1) return left + width / 2;
      if (hasTimeAxis) return left + ((times[index] - timeOrigin) / timeSpan) * width;
      return left + (index / (n - 1)) * width;
    });
    function xFor(index) {
      return xPositions[index];
    }

    const equities = points.map(function (p) {
      return requireFinite(p.equity, payload.final_equity);
    });
    let minEq = Math.min.apply(null, equities.concat([payload.initial_capital]));
    let maxEq = Math.max.apply(null, equities.concat([payload.initial_capital]));
    if (minEq === maxEq) {
      minEq -= 1;
      maxEq += 1;
    }
    const padEq = (maxEq - minEq) * 0.08;
    minEq -= padEq;
    maxEq += padEq;
    function yEq(value) {
      return equityBottom - ((value - minEq) / (maxEq - minEq)) * (equityBottom - top);
    }

    // Equity grid lines and labels (use full precision when range is narrow so ticks stay distinct).
    const usePreciseTicks = maxEq - minEq < Math.max(1000, Math.abs(maxEq) * 0.05);
    for (let i = 0; i <= 3; i += 1) {
      const value = minEq + ((maxEq - minEq) * i) / 3;
      const y = yEq(value);
      svg.appendChild(
        svgEl("line", {
          x1: left,
          x2: W - right,
          y1: y,
          y2: y,
          class: "chart-grid",
        })
      );
      const label = svgEl("text", {
        x: left - 10,
        y: y + 4,
        "text-anchor": "end",
        class: "chart-axis-label",
      });
      label.textContent = usePreciseTicks ? fmtMoney(value) : fmtCompact(value);
      svg.appendChild(label);
    }

    // Initial capital baseline.
    const initialY = yEq(payload.initial_capital);
    svg.appendChild(
      svgEl("line", {
        x1: left,
        x2: W - right,
        y1: initialY,
        y2: initialY,
        class: "chart-baseline",
      })
    );
    const initialTag = svgEl("text", {
      x: W - right,
      y: initialY - 6,
      "text-anchor": "end",
      class: "chart-baseline-label",
    });
    initialTag.textContent = "Initial " + (usePreciseTicks ? fmtMoney(payload.initial_capital) : fmtCompact(payload.initial_capital));
    svg.appendChild(initialTag);

    // Equity line and fill.
    const linePoints = points
      .map(function (p, i) {
        return xFor(i).toFixed(2) + "," + yEq(requireFinite(p.equity, payload.final_equity)).toFixed(2);
      })
      .join(" ");
    const areaPoints =
      xFor(0).toFixed(2) +
      "," +
      equityBottom +
      " " +
      linePoints +
      " " +
      xFor(n - 1).toFixed(2) +
      "," +
      equityBottom;
    svg.appendChild(svgEl("polygon", { points: areaPoints, fill: "url(#equity-fill)" }));
    svg.appendChild(svgEl("polyline", { points: linePoints, class: "equity-line" }));

    // Drawdown panel.
    const drawdowns = points.map(function (p) {
      return requireFinite(p.drawdown, 0);
    });
    const minDdRaw = Math.min.apply(null, drawdowns.concat([0]));
    const minDd = minDdRaw < 0 ? minDdRaw * 1.12 : -0.01;
    function yDd(value) {
      return drawdownTop + (value / minDd) * (drawdownBottom - drawdownTop);
    }
    svg.appendChild(
      svgEl("line", {
        x1: left,
        x2: W - right,
        y1: drawdownTop,
        y2: drawdownTop,
        class: "chart-grid",
      })
    );
    svg.appendChild(
      svgEl("line", {
        x1: left,
        x2: W - right,
        y1: drawdownBottom,
        y2: drawdownBottom,
        class: "chart-grid",
      })
    );
    const ddStartX = xFor(0);
    const ddLine = points
      .map(function (p, i) {
        return xFor(i).toFixed(2) + "," + yDd(drawdowns[i]).toFixed(2);
      })
      .join(" ");
    svg.appendChild(
      svgEl("polygon", {
        points:
          ddStartX.toFixed(2) +
          "," +
          drawdownTop +
          " " +
          ddLine +
          " " +
          xFor(n - 1).toFixed(2) +
          "," +
          drawdownTop,
        fill: "url(#drawdown-fill)",
      })
    );
    svg.appendChild(svgEl("polyline", { points: ddLine, class: "drawdown-line" }));

    const ddTopLabel = svgEl("text", {
      x: left - 10,
      y: drawdownTop + 4,
      "text-anchor": "end",
      class: "chart-axis-label",
    });
    ddTopLabel.textContent = "0%";
    svg.appendChild(ddTopLabel);
    const ddBottomLabel = svgEl("text", {
      x: left - 10,
      y: drawdownBottom + 4,
      "text-anchor": "end",
      class: "chart-axis-label",
    });
    ddBottomLabel.textContent = fmtPercent(minDd, 1);
    svg.appendChild(ddBottomLabel);
    const ddTitle = svgEl("text", {
      x: left,
      y: drawdownTop - 8,
      class: "chart-panel-label",
    });
    ddTitle.textContent = "Drawdown";
    svg.appendChild(ddTitle);
    const eqTitle = svgEl("text", {
      x: left,
      y: top - 4,
      class: "chart-panel-label",
    });
    eqTitle.textContent = "Portfolio equity";
    svg.appendChild(eqTitle);

    // X-axis labels.
    const tickCount = Math.min(6, n);
    const tickIndices = [];
    for (let t = 0; t < tickCount; t += 1) {
      tickIndices.push(tickCount === 1 ? 0 : Math.round((t / (tickCount - 1)) * (n - 1)));
    }
    const uniqueTicks = tickIndices.filter(function (value, index, arr) {
      return arr.indexOf(value) === index;
    });
    uniqueTicks.forEach(function (index) {
      const x = xFor(index);
      const tick = svgEl("text", {
        x: x,
        y: axisY,
        "text-anchor": index === 0 ? "start" : index === n - 1 && n > 1 ? "end" : "middle",
        class: "chart-axis-label",
      });
      tick.textContent = fmtDateTime(points[index].timestamp);
      svg.appendChild(tick);
    });

    // Hover interaction layer.
    const crosshair = svgEl("line", {
      x1: 0,
      x2: 0,
      y1: top,
      y2: drawdownBottom,
      class: "chart-crosshair",
    });
    crosshair.style.display = "none";
    svg.appendChild(crosshair);

    const dot = svgEl("circle", { r: 5, class: "equity-dot" });
    dot.style.display = "none";
    svg.appendChild(dot);

    const overlay = svgEl("rect", {
      x: left,
      y: top,
      width: width,
      height: drawdownBottom - top,
      fill: "transparent",
      class: "chart-overlay",
    });
    svg.appendChild(overlay);

    const tooltip = el("div", "chart-tooltip");
    tooltip.hidden = true;
    tooltip.setAttribute("role", "status");
    tooltip.setAttribute("aria-live", "off");

    let activeIndex = null;
    function showIndex(index, clientX, clientY) {
      const safeIndex = Math.max(0, Math.min(n - 1, index));
      activeIndex = safeIndex;
      const point = points[safeIndex];
      const x = xFor(safeIndex);
      const y = yEq(requireFinite(point.equity, payload.final_equity));
      crosshair.setAttribute("x1", x);
      crosshair.setAttribute("x2", x);
      crosshair.style.display = "";
      dot.setAttribute("cx", x);
      dot.setAttribute("cy", y);
      dot.style.display = "";

      clear(tooltip);
      tooltip.appendChild(el("p", "tooltip-date", fmtFullDateTime(point.timestamp)));
      tooltip.appendChild(el("p", "tooltip-row", "Bar " + point.bar_index));
      const eqRow = el("p", "tooltip-row");
      eqRow.appendChild(el("span", null, "Equity"));
      eqRow.appendChild(el("strong", null, fmtMoney(point.equity)));
      tooltip.appendChild(eqRow);
      const cashRow = el("p", "tooltip-row");
      cashRow.appendChild(el("span", null, "Cash"));
      cashRow.appendChild(el("strong", null, fmtMoney(point.cash)));
      tooltip.appendChild(cashRow);
      const mvRow = el("p", "tooltip-row");
      mvRow.appendChild(el("span", null, "Market value"));
      mvRow.appendChild(el("strong", null, fmtMoney(point.market_value)));
      tooltip.appendChild(mvRow);
      const ddRow = el("p", "tooltip-row");
      ddRow.appendChild(el("span", null, "Drawdown"));
      ddRow.appendChild(el("strong", null, fmtPercent(point.drawdown)));
      tooltip.appendChild(ddRow);

      tooltip.hidden = false;
      const hostRect = host.getBoundingClientRect();
      const svgRect = svg.getBoundingClientRect();
      let tipX;
      if (clientX !== undefined && clientY !== undefined) {
        tipX = clientX - hostRect.left + 14;
      } else {
        tipX = (x / W) * svgRect.width + 14;
      }
      const tipWidth = tooltip.offsetWidth || 190;
      if (tipX + tipWidth > hostRect.width - 4) {
        tipX = Math.max(4, tipX - tipWidth - 28);
      }
      tooltip.style.left = tipX + "px";
      tooltip.style.top = "12px";
    }

    function hideTooltip() {
      activeIndex = null;
      crosshair.style.display = "none";
      dot.style.display = "none";
      tooltip.hidden = true;
    }

    function indexFromClientX(clientX) {
      const rect = svg.getBoundingClientRect();
      if (!rect.width) return 0;
      const svgX = ((clientX - rect.left) / rect.width) * W;
      if (n === 1) return 0;
      let bestIndex = 0;
      let bestDistance = Infinity;
      xPositions.forEach(function (x, index) {
        const distance = Math.abs(x - svgX);
        if (distance < bestDistance) {
          bestDistance = distance;
          bestIndex = index;
        }
      });
      return bestIndex;
    }

    overlay.addEventListener("pointermove", function (event) {
      showIndex(indexFromClientX(event.clientX), event.clientX, event.clientY);
    });
    overlay.addEventListener("pointerleave", hideTooltip);
    svg.addEventListener("pointerleave", hideTooltip);
    svg.addEventListener("blur", hideTooltip);
    svg.addEventListener("keydown", function (event) {
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight" && event.key !== "Home" && event.key !== "End") {
        return;
      }
      event.preventDefault();
      let next = activeIndex === null ? 0 : activeIndex;
      if (event.key === "ArrowLeft") next -= 1;
      if (event.key === "ArrowRight") next += 1;
      if (event.key === "Home") next = 0;
      if (event.key === "End") next = n - 1;
      showIndex(Math.max(0, Math.min(n - 1, next)));
    });

    host.appendChild(svg);
    host.appendChild(tooltip);
  }

  function renderEquityTable(payload) {
    const host = $("equity-table");
    clear(host);
    if (!payload.equity_curve.length) {
      host.appendChild(el("p", "empty-state", "No equity observations to display."));
      return;
    }
    const table = el("table", "data-table");
    const head = document.createElement("thead");
    const headRow = document.createElement("tr");
    ["Bar", "Timestamp (UTC)", "Cash", "Market value", "Equity", "Drawdown"].forEach(function (label) {
      headRow.appendChild(el("th", null, label));
    });
    head.appendChild(headRow);
    table.appendChild(head);

    const body = document.createElement("tbody");
    payload.equity_curve.forEach(function (point) {
      const row = document.createElement("tr");
      row.appendChild(el("td", "num", point.bar_index));
      row.appendChild(el("td", "mono", fmtFullDateTime(point.timestamp)));
      row.appendChild(el("td", "num", fmtMoney(point.cash)));
      row.appendChild(el("td", "num", fmtMoney(point.market_value)));
      row.appendChild(el("td", "num strong", fmtMoney(point.equity)));
      const dd = fmtPercent(point.drawdown);
      const ddCell = el("td", "num " + (isNum(point.drawdown) && point.drawdown < 0 ? "negative" : "neutral"), dd);
      row.appendChild(ddCell);
      body.appendChild(row);
    });
    table.appendChild(body);
    host.appendChild(table);
  }

  function renderWarnings(payload) {
    const host = $("warnings-list");
    clear(host);
    if (!payload.warnings.length) {
      const empty = el("div", "empty-block");
      empty.appendChild(el("p", "empty-title", "No simulation warnings"));
      empty.appendChild(el("p", "empty-state", "Validation and simulation completed without diagnostics."));
      host.appendChild(empty);
      return;
    }
    const list = el("ul", "warning-list");
    payload.warnings.forEach(function (warning) {
      const li = el("li", "warning-item");
      const head = el("div", "warning-head");
      head.appendChild(el("span", "warning-code", warning.code || "WARNING"));
      if (warning.bar_index !== null && warning.bar_index !== undefined) {
        head.appendChild(el("span", "warning-meta", "Bar " + warning.bar_index));
      }
      li.appendChild(head);
      li.appendChild(el("p", "warning-message", warning.message || ""));
      if (warning.timestamp) {
        li.appendChild(el("p", "warning-meta", fmtFullDateTime(warning.timestamp)));
      }
      if (isObject(warning.context) && Object.keys(warning.context).length) {
        const context = el("p", "warning-context", formatAssumptionValue(warning.context));
        li.appendChild(context);
      }
      list.appendChild(li);
    });
    host.appendChild(list);
  }

  function renderOpenPositions(payload) {
    const host = $("open-positions");
    clear(host);
    if (!payload.open_positions || !payload.open_positions.length) {
      host.appendChild(
        el("p", "empty-state", "No open positions at the end of this simulation.")
      );
      return;
    }
    const table = el("table", "data-table compact-table");
    const head = document.createElement("thead");
    const headRow = document.createElement("tr");
    ["Symbol", "Qty", "Avg entry", "Mark", "Unrealized net"].forEach(function (label) {
      headRow.appendChild(el("th", null, label));
    });
    head.appendChild(headRow);
    table.appendChild(head);
    const body = document.createElement("tbody");
    payload.open_positions.forEach(function (position) {
      const row = document.createElement("tr");
      row.appendChild(el("td", "strong", position.symbol || EM_DASH));
      row.appendChild(el("td", "num", fmtQuantity(position.quantity)));
      row.appendChild(el("td", "num", fmtMoney(position.average_entry_price)));
      row.appendChild(el("td", "num", fmtMoney(position.market_price)));
      row.appendChild(
        el(
          "td",
          "num " + directionClass(position.unrealized_net_pnl),
          fmtSignedMoney(position.unrealized_net_pnl)
        )
      );
      body.appendChild(row);
    });
    table.appendChild(body);
    host.appendChild(table);
  }

  function renderAssumptions(payload) {
    const host = $("assumptions-grid");
    clear(host);
    const assumptions = payload.assumptions || {};
    const priority = [
      "execution_model",
      "order_types",
      "long_only",
      "partial_fills",
      "commission",
      "slippage",
      "spread",
      "gap_policy",
      "max_open_orders_per_symbol",
      "periods_per_year",
      "risk_free_rate_annual",
      "engine_version",
    ];
    const keys = priority.filter(function (key) {
      return key in assumptions;
    });
    Object.keys(assumptions)
      .sort()
      .forEach(function (key) {
        if (!keys.includes(key) && key !== "data_sha256" && key !== "data_rows" && key !== "data_start" && key !== "data_end") {
          keys.push(key);
        }
      });

    if (!keys.length) {
      host.appendChild(el("p", "empty-state", "No assumption metadata provided."));
      return;
    }
    keys.forEach(function (key) {
      const item = el("div", "assumption-item");
      item.appendChild(el("p", "assumption-label", humanLabel(key)));
      const value = formatAssumptionValue(assumptions[key]);
      const valueEl = el("p", "assumption-value", value || EM_DASH);
      if (key === "execution_model") valueEl.classList.add("mono");
      if (
        (key === "long_only" || key === "partial_fills") &&
        typeof assumptions[key] === "boolean"
      ) {
        valueEl.appendChild(document.createTextNode(""));
      }
      item.appendChild(valueEl);
      host.appendChild(item);
    });
  }

  function emptyTable(host, message) {
    clear(host);
    host.appendChild(el("p", "empty-state", message));
  }

  function renderTrades(payload) {
    const host = $("trades-table");
    const count = $("trades-count");
    count.textContent = payload.trades.length + " closed";
    clear(host);
    if (!payload.trades.length) {
      emptyTable(host, "No closed trades in this result.");
      return;
    }
    const table = el("table", "data-table");
    const columns = [
      "Trade",
      "Symbol",
      "Side",
      "Qty",
      "Entry",
      "Entry price",
      "Exit",
      "Exit price",
      "Gross P&L",
      "Commissions",
      "Slippage",
      "Net P&L",
    ];
    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    columns.forEach(function (column) {
      headRow.appendChild(el("th", null, column));
    });
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = document.createElement("tbody");
    payload.trades.forEach(function (trade) {
      const row = document.createElement("tr");
      row.appendChild(el("td", "mono", trade.trade_id || EM_DASH));
      row.appendChild(el("td", "strong", trade.symbol || EM_DASH));
      row.appendChild(el("td", null, titleCase(trade.direction || "long")));
      row.appendChild(el("td", "num", fmtQuantity(trade.quantity)));
      row.appendChild(el("td", "mono", fmtDateTime(trade.entry_timestamp)));
      row.appendChild(el("td", "num", fmtMoney(trade.entry_price)));
      row.appendChild(el("td", "mono", fmtDateTime(trade.exit_timestamp)));
      row.appendChild(el("td", "num", fmtMoney(trade.exit_price)));
      row.appendChild(
        el("td", "num " + directionClass(trade.gross_pnl), fmtSignedMoney(trade.gross_pnl))
      );
      row.appendChild(el("td", "num", fmtMoney(trade.total_commissions)));
      row.appendChild(el("td", "num", fmtMoney(trade.slippage_cost)));
      row.appendChild(
        el("td", "num strong " + directionClass(trade.net_pnl), fmtSignedMoney(trade.net_pnl))
      );
      tbody.appendChild(row);
    });
    table.appendChild(tbody);
    host.appendChild(table);
  }

  function statusChip(status) {
    const value = String(status || "unknown");
    const cls =
      value === "filled"
        ? "chip-filled"
        : value === "rejected" || value === "expired"
          ? "chip-rejected"
          : value === "pending"
            ? "chip-pending"
            : "chip-neutral";
    return el("span", "chip " + cls, titleCase(value));
  }

  function sideChip(side) {
    const value = String(side || "").toLowerCase();
    return el("span", "side-chip side-" + (value === "sell" ? "sell" : "buy"), titleCase(value));
  }

  function renderOrders(payload) {
    const host = $("orders-table");
    const count = $("orders-count");
    count.textContent = payload.orders.length + " total";
    clear(host);
    if (!payload.orders.length) {
      emptyTable(host, "No orders were created.");
      return;
    }
    const table = el("table", "data-table");
    const columns = [
      "Order",
      "Side",
      "Type",
      "Qty",
      "Signal bar",
      "Eligible bar",
      "Status",
      "Fill price",
      "Reason",
    ];
    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    columns.forEach(function (column) {
      headRow.appendChild(el("th", null, column));
    });
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = document.createElement("tbody");
    payload.orders.forEach(function (order) {
      const row = document.createElement("tr");
      row.appendChild(el("td", "mono", order.order_id || EM_DASH));
      const sideCell = document.createElement("td");
      sideCell.appendChild(sideChip(order.side));
      row.appendChild(sideCell);
      row.appendChild(el("td", null, titleCase(order.order_type || "market")));
      row.appendChild(el("td", "num", fmtQuantity(order.quantity)));
      row.appendChild(el("td", "num", order.signal_bar_index));
      row.appendChild(el("td", "num", order.eligible_bar_index));
      const statusCell = document.createElement("td");
      statusCell.appendChild(statusChip(order.status));
      row.appendChild(statusCell);
      row.appendChild(
        el(
          "td",
          "num",
          order.average_fill_price !== null && order.average_fill_price !== undefined
            ? fmtMoney(order.average_fill_price)
            : EM_DASH
        )
      );
      const reason = order.rejection_reason || order.signal_reason || EM_DASH;
      const reasonCell = el(
        "td",
        "reason-cell" + (order.rejection_reason ? " negative" : ""),
        reason
      );
      reasonCell.title = reason;
      row.appendChild(reasonCell);
      tbody.appendChild(row);
    });
    table.appendChild(tbody);
    host.appendChild(table);
  }

  function renderExecutions(payload) {
    const host = $("executions-table");
    const count = $("executions-count");
    count.textContent = payload.executions.length + " fills";
    clear(host);
    if (!payload.executions.length) {
      emptyTable(host, "No executions were simulated.");
      return;
    }
    const table = el("table", "data-table");
    const columns = [
      "Execution",
      "Order",
      "Bar",
      "Side",
      "Qty",
      "Reference",
      "Fill",
      "Slip / share",
      "Notional",
      "Commission",
      "Slip cost",
    ];
    const thead = document.createElement("thead");
    const headRow = document.createElement("tr");
    columns.forEach(function (column) {
      headRow.appendChild(el("th", null, column));
    });
    thead.appendChild(headRow);
    table.appendChild(thead);

    const tbody = document.createElement("tbody");
    payload.executions.forEach(function (execution) {
      const row = document.createElement("tr");
      row.appendChild(el("td", "mono", execution.execution_id || EM_DASH));
      row.appendChild(el("td", "mono", execution.order_id || EM_DASH));
      row.appendChild(el("td", "num", execution.bar_index));
      const sideCell = document.createElement("td");
      sideCell.appendChild(sideChip(execution.side));
      row.appendChild(sideCell);
      row.appendChild(el("td", "num", fmtQuantity(execution.quantity)));
      row.appendChild(el("td", "num", fmtMoney(execution.reference_price)));
      row.appendChild(el("td", "num strong", fmtMoney(execution.execution_price)));
      row.appendChild(el("td", "num", fmtMoney(execution.slippage_per_share, { digits: 4 })));
      row.appendChild(el("td", "num", fmtMoney(execution.notional)));
      row.appendChild(el("td", "num", fmtMoney(execution.commission)));
      row.appendChild(el("td", "num", fmtMoney(execution.slippage_cost)));
      tbody.appendChild(row);
    });
    table.appendChild(tbody);
    host.appendChild(table);
  }

  function renderProvenance(payload) {
    const host = $("provenance-grid");
    clear(host);
    const snap = payload.data_snapshot || {};
    const items = [
      ["Symbol", snap.symbol || EM_DASH],
      ["Rows", snap.row_count !== undefined ? fmtNumber(snap.row_count, 0) : EM_DASH],
      ["Start", fmtFullDateTime(snap.start_timestamp)],
      ["End", fmtFullDateTime(snap.end_timestamp)],
      ["Timezone", snap.timezone || EM_DASH],
      [
        "Bar interval",
        isNum(snap.bar_interval_seconds)
          ? fmtNumber(snap.bar_interval_seconds, 0) + " seconds"
          : EM_DASH,
      ],
      [
        "Detected gaps",
        Array.isArray(snap.gaps)
          ? String(snap.gaps.length)
          : snap.gaps !== undefined
            ? String(snap.gaps)
            : EM_DASH,
      ],
      ["Validator", snap.validator_version || EM_DASH],
      [
        "Columns",
        Array.isArray(snap.columns) ? snap.columns.join(", ") : EM_DASH,
      ],
      ["SHA-256", snap.sha256 || EM_DASH],
    ];
    items.forEach(function (pair) {
      const item = el("div", "assumption-item provenance-item");
      item.appendChild(el("p", "assumption-label", pair[0]));
      const value = el("p", "assumption-value", pair[1]);
      if (pair[0] === "SHA-256" || pair[0] === "Columns") value.classList.add("mono", "breakable");
      item.appendChild(value);
      host.appendChild(item);
    });
  }

  function renderStructuredSlot(host, payload, emptyMessage) {
    clear(host);
    if (!payload) {
      host.appendChild(el("p", "empty-state", emptyMessage));
      return;
    }
    if (typeof payload === "string") {
      host.appendChild(el("p", "slot-text", payload));
      return;
    }
    if (Array.isArray(payload)) {
      const list = el("ul", "slot-list");
      payload.forEach(function (item) {
        list.appendChild(el("li", "slot-text", typeof item === "string" ? item : JSON.stringify(item)));
      });
      host.appendChild(list);
      return;
    }
    if (isObject(payload)) {
      const dl = el("dl", "slot-grid");
      Object.keys(payload).forEach(function (key) {
        const group = el("div", "slot-row");
        group.appendChild(el("dt", null, humanLabel(key)));
        const dd = el("dd", null, formatAssumptionValue(payload[key]));
        group.appendChild(dd);
        dl.appendChild(group);
      });
      host.appendChild(dl);
      return;
    }
    host.appendChild(el("p", "slot-text", String(payload)));
  }

  function renderRiskGateAndAgent() {
    renderStructuredSlot(
      $("risk-gate-slot"),
      state.riskGate,
      "Not connected. Future integrations can call TradeXBacktestDashboard.setRiskGate(payload)."
    );
    renderStructuredSlot(
      $("agent-context-slot"),
      state.agentContext,
      "Not connected. Future integrations can call TradeXBacktestDashboard.setAgentContext(payload)."
    );
  }

  function renderAll(payload) {
    renderHeader(payload);
    renderMetrics(payload);
    renderEquityChart(payload);
    renderEquityTable(payload);
    renderWarnings(payload);
    renderOpenPositions(payload);
    renderAssumptions(payload);
    renderTrades(payload);
    renderOrders(payload);
    renderExecutions(payload);
    renderProvenance(payload);
    renderRiskGateAndAgent();

    const badge = $("data-source-badge");
    if (state.source === "sample") {
      badge.textContent = "Sample run";
      badge.className = "badge badge-sample";
    } else {
      badge.textContent = "Loaded JSON";
      badge.className = "badge badge-loaded";
    }
    const notice = $("sample-notice");
    notice.hidden = state.source !== "sample";

    const error = $("error-banner");
    error.hidden = true;
    error.textContent = "";
  }

  function showError(message) {
    const error = $("error-banner");
    error.textContent = message;
    error.hidden = false;
  }

  function loadResult(payload, source) {
    const validated = validatePayload(payload);
    state.payload = validated;
    state.source = source || "loaded";
    renderAll(validated);
    return validated;
  }

  function resetSample() {
    const sample = window.TRADEX_SAMPLE_RESULT;
    if (!sample) {
      showError("Sample result is unavailable. Run python -m frontend.backtesting.export_sample.");
      return;
    }
    try {
      validatePayload(sample);
    } catch (error) {
      showError(
        "Could not load sample: " + (error && error.message ? error.message : String(error))
      );
      return;
    }
    state.riskGate = null;
    state.agentContext = null;
    loadResult(sample, "sample");
  }

  function setupFileInput() {
    const input = $("file-input");
    input.addEventListener("change", function () {
      const file = input.files && input.files[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = function () {
        try {
          const parsed = JSON.parse(String(reader.result));
          loadResult(parsed, "loaded");
        } catch (error) {
          showError(
            "Could not load " + file.name + ": " + (error && error.message ? error.message : String(error))
          );
        } finally {
          input.value = "";
        }
      };
      reader.onerror = function () {
        showError("Could not read " + file.name + ".");
        input.value = "";
      };
      reader.readAsText(file);
    });
  }

  const API_STORAGE_KEY = "tradex_api_base_url";

  function readStoredApiBaseUrl() {
    if (typeof window.TRADEX_API_BASE_URL === "string" && window.TRADEX_API_BASE_URL.trim()) {
      return window.TRADEX_API_BASE_URL.trim().replace(/\/+$/, "");
    }
    try {
      const saved = window.localStorage && window.localStorage.getItem(API_STORAGE_KEY);
      return saved ? saved.trim().replace(/\/+$/, "") : "";
    } catch (_err) {
      return "";
    }
  }

  function getApiBaseUrl() {
    const input = $("api-base-url");
    if (input && typeof input.value === "string") {
      return input.value.trim().replace(/\/+$/, "");
    }
    return readStoredApiBaseUrl();
  }

  function setApiBaseUrl(url) {
    const normalized = typeof url === "string" ? url.trim().replace(/\/+$/, "") : "";
    const input = $("api-base-url");
    if (input) input.value = normalized;
    try {
      if (window.localStorage) {
        if (normalized) {
          window.localStorage.setItem(API_STORAGE_KEY, normalized);
        } else {
          window.localStorage.removeItem(API_STORAGE_KEY);
        }
      }
    } catch (_err) {
      // Ignore storage errors in restricted browsing modes.
    }
    return normalized;
  }

  function setApiStatus(message, tone) {
    const elStatus = $("api-status-message");
    if (!elStatus) return;
    elStatus.textContent = message;
    elStatus.className = "api-status-message" + (tone ? " api-status-" + tone : "");
  }

  function apiUrl(path) {
    const base = getApiBaseUrl();
    return base ? base + path : path;
  }

  async function checkApi() {
    setApiStatus("Checking backend API health…", "loading");
    try {
      const response = await fetch(apiUrl("/health"), {
        method: "GET",
        headers: { Accept: "application/json" },
      });
      if (!response.ok) {
        throw new Error("Health check returned status " + response.status);
      }
      const data = await response.json();
      setApiStatus(
        "Connected — status: " + (data && data.status ? data.status : "ok") + " (Paper mode; Risk Gate not implemented).",
        "success"
      );
      return data;
    } catch (error) {
      setApiStatus(
        "API unavailable: " + (error && error.message ? error.message : String(error)) + " — Sample and JSON upload remain available.",
        "error"
      );
      throw error;
    }
  }

  async function runBacktestViaApi(requestPayload) {
    setApiStatus("Submitting READY proposal backtest to backend engine…", "loading");
    try {
      const response = await fetch(apiUrl("/api/v1/backtests/run-proposal"), {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify(requestPayload),
      });
      const data = await response.json().catch(function () {
        return {};
      });
      if (!response.ok) {
        const detail = data && data.detail ? String(data.detail) : "Request failed with status " + response.status;
        throw new Error(detail);
      }
      if (!data || !data.result) {
        throw new Error("Backend response did not include a serialized result payload.");
      }
      state.agentContext = data.provenance || null;
      state.riskGate = data.risk_gate || {
        status: "not_implemented",
        verdict: null,
        note: "Risk Gate is not implemented in this MVP.",
      };
      loadResult(data.result, "loaded");
      setApiStatus(
        "Backtest complete — paper mode (" +
          (data.trading_mode || "PAPER") +
          "). Risk Gate: not implemented.",
        "success"
      );
      return data;
    } catch (error) {
      const message = error && error.message ? error.message : String(error);
      setApiStatus("Backtest request failed: " + message, "error");
      showError("API backtest failed: " + message);
      throw error;
    }
  }

  function setupApiControls() {
    const input = $("api-base-url");
    if (input) {
      input.value = readStoredApiBaseUrl();
      input.addEventListener("change", function () {
        setApiBaseUrl(input.value);
      });
    }
    const checkBtn = $("api-check-btn");
    if (checkBtn) {
      checkBtn.addEventListener("click", function () {
        checkApi().catch(function () {
          // Error state already rendered in #api-status-message.
        });
      });
    }
    const proposalInput = $("api-proposal-input");
    if (proposalInput) {
      proposalInput.addEventListener("change", function () {
        const file = proposalInput.files && proposalInput.files[0];
        if (!file) return;
        const reader = new FileReader();
        reader.onload = function () {
          try {
            const parsed = JSON.parse(String(reader.result));
            runBacktestViaApi(parsed).catch(function () {
              // Error state already rendered.
            });
          } catch (error) {
            setApiStatus(
              "Could not parse " + file.name + ": " + (error && error.message ? error.message : String(error)),
              "error"
            );
          } finally {
            proposalInput.value = "";
          }
        };
        reader.onerror = function () {
          setApiStatus("Could not read " + file.name + ".", "error");
          proposalInput.value = "";
        };
        reader.readAsText(file);
      });
    }
  }

  function init() {
    setupFileInput();
    setupApiControls();
    $("reset-sample").addEventListener("click", resetSample);
    if (window.TRADEX_SAMPLE_RESULT) {
      loadResult(window.TRADEX_SAMPLE_RESULT, "sample");
    } else {
      showError("No sample payload found. Run python -m frontend.backtesting.export_sample to generate it.");
    }

    window.TradeXBacktestDashboard = {
      loadResult: function (payload) {
        return loadResult(payload, "loaded");
      },
      getResult: function () {
        return state.payload;
      },
      resetSample: resetSample,
      setRiskGate: function (payload) {
        state.riskGate = payload === undefined ? null : payload;
        renderRiskGateAndAgent();
      },
      setAgentContext: function (payload) {
        state.agentContext = payload === undefined ? null : payload;
        renderRiskGateAndAgent();
      },
      getApiBaseUrl: getApiBaseUrl,
      setApiBaseUrl: setApiBaseUrl,
      checkApi: checkApi,
      runBacktestViaApi: runBacktestViaApi,
    };
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
