# Evaluate the pinned station M7 models without BAM prediction-time binning.
suppressPackageStartupMessages(library(mgcv))
args <- commandArgs(trailingOnly = TRUE)
stopifnot(length(args) == 3L)
fit <- readRDS(args[1])
d <- read.csv(args[2], stringsAsFactors = FALSE, check.names = FALSE)
vars <- setdiff(names(d), c("station", "season", "date"))
stopifnot(inherits(fit, "gam"), fit$family$family == "binomial",
          fit$family$link == "cloglog", setequal(all.vars(formula(fit))[-1L], vars),
          nrow(d) > 0, !anyDuplicated(d[c("station", "date")]),
          all(vapply(d[vars], function(x) all(is.finite(x)), logical(1))))
eta <- as.numeric(predict(fit, d, type = "link", discrete = FALSE))
risk <- exp(eta)
hazard <- -expm1(-risk)
direct <- as.numeric(predict(fit, d, type = "response", discrete = FALSE))
stopifnot(all(is.finite(eta)), max(abs(hazard - direct)) < 1e-12)
cdf <- numeric(nrow(d))
for (idx in split(seq_len(nrow(d)), interaction(d$station, d$season))) {
  stopifnot(all(diff(as.Date(d$date[idx])) == 1))
  cdf[idx] <- -expm1(-cumsum(risk[idx]))
  stopifnot(all(diff(cdf[idx]) >= 0), all(cdf[idx] >= hazard[idx]), all(cdf[idx] <= 1))
}
bounds <- vapply(fit$model[vars], range, numeric(2), na.rm = TRUE)
outside <- vapply(seq_len(nrow(d)), function(i) {
  row <- unlist(d[i, vars], use.names = FALSE)
  paste(vars[row < bounds[1, ] | row > bounds[2, ]], collapse = "|")
}, character(1))
write.csv(data.frame(station = d$station, date = d$date, hazard = sprintf("%.17g", hazard),
                     cdf = sprintf("%.17g", cdf), outside = outside), args[3], row.names = FALSE)
cat("Active-risk rows:", nrow(d), "direct mgcv max difference:", max(abs(hazard - direct)),
    "with training-range excursions:", sum(nzchar(outside)), "\n")
