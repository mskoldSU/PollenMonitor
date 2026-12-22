# Operational birch and hazel M7 predictions on the complete native regional grid.
# Recompute the season from immutable daily archives, then append current
# forecast days. Never accumulate future predictions into historical state.
suppressPackageStartupMessages({library(mgcv); library(ncdf4)})
args <- commandArgs(trailingOnly=TRUE)
hazel <- length(args)==5L && args[5]=="hazel"
if (!hazel && length(args) != 4L) stop("Usage: Rscript predict_birch.R M7.rds history_dir combined.nc output_dir [hazel]")
fit <- readRDS(args[1]); history <- args[2]; forecast_path <- args[3]; dest <- args[4]
dir.create(dest,recursive=TRUE,showWarnings=FALSE)
vars <- if (hazel) c("gdd0_jan1","temp","vpd") else c("doy","gdd","chill","temp","precip","wind","vpd")
stopifnot(inherits(fit,"gam"), family(fit)$family=="binomial", family(fit)$link=="cloglog",
          setequal(all.vars(formula(fit))[-1L],vars))
bounds <- vapply(fit$model[vars],range,numeric(2),na.rm=TRUE)
forecast <- nc_open(forecast_path)
x <- ncvar_get(forecast,"rlon"); y <- ncvar_get(forecast,"rlat")
nx <- length(x); ny <- length(y); n <- nx*ny
stopifnot(nx==750L,ny==800L)
times <- ncvar_get(forecast,"time")
days <- as.Date(as.POSIXct(times*3600,origin="1970-01-01",tz="UTC"),tz="UTC")
stopifnot(length(days)>0L,all(diff(days)==1))
first <- days[1]; last <- tail(days,1)
year <- as.integer(format(first,"%Y"))+as.integer(as.integer(format(first,"%m"))>=11)
winter_start <- as.Date(sprintf("%d-11-01",year-1))
winter_end <- as.Date(sprintf("%d-03-01",year))-1
risk_start <- as.Date(sprintf("%d-01-01",year))+59
risk_end <- as.Date(sprintf("%d-01-01",year))+299
if (hazel) {
  risk_start <- as.Date(sprintf("%d-01-01",year))
  risk_end <- risk_start+99
  if (last<risk_start) {
    nc_close(forecast)
    message("Outside hazel risk days 1–100")
    quit(status=0)
  }
}
all_days <- seq(if (hazel) risk_start else winter_start,min(last,risk_end),by="day")
names_nc <- if (hazel) c("temp_mean","vpd_max") else c("temp_mean","precip_sum","wind_mean","vpd_max")
check_grid <- function(f) {
  stopifnot(isTRUE(all.equal(as.numeric(ncvar_get(f,"rlon")),as.numeric(x),tolerance=1e-6)),
            isTRUE(all.equal(as.numeric(ncvar_get(f,"rlat")),as.numeric(y),tolerance=1e-6)))
}
read_fields <- function(day,need_full=FALSE) {
  if (day>=first) {
    idx <- match(day,days)
    if (is.na(idx)) stop("Missing forecast date: ",day)
    f <- forecast
  } else {
    full <- file.path(history,paste0("regional-",day,".nc"))
    temp <- file.path(history,paste0("regional-temperature-",day,".nc"))
    path <- if (file.exists(full)) full else temp
    if (!file.exists(path)) stop("Missing archive day: ",day)
    f <- nc_open(path)
    on.exit(nc_close(f))
    check_grid(f)
    if (!identical(ncatt_get(f,0,"date_utc")$value,as.character(day))) stop("Archive date mismatch")
    idx <- 1L
  }
  selected <- if (need_full) names_nc else names_nc[1]
  if (!all(selected %in% names(f$var))) stop("Missing required weather fields: ",day)
  out <- lapply(selected,function(v) {
    if (hazel) stopifnot(f$var[[v]]$units==switch(v,temp_mean="degree_Celsius",vpd_max="kPa"))
    a <- as.vector(ncvar_get(f,v,start=c(1,1,idx),count=c(nx,ny,1)))
    if (length(a)!=n || any(!is.finite(a))) stop("Invalid field ",v," on ",day)
    a
  })
  names(out) <- selected
  out
}
# All arrays use R/netCDF x-fastest, y-second order.
chill <- numeric(n); gdd <- numeric(n); H <- numeric(n)
# First six preceding days are needed for rolling weather windows at DOY 60.
roll_start <- risk_start-6
if (!hazel) {pr <- matrix(0,n,7); wi <- matrix(0,n,7); j <- 0L}
# When the model is inactive before DOY 60, publish the chilling history and
# no onset estimate. After DOY 300 the onset model is outside its risk window.
outdays <- if (last<risk_start) days else seq(risk_start,min(last,risk_end),by="day")
if (last>=risk_start && first>risk_end) outdays <- seq(risk_start,risk_end,by="day")
xd <- ncdim_def("rlon","degrees",x); yd <- ncdim_def("rlat","degrees",y)
td <- ncdim_def("time","days since 1970-01-01",as.numeric(outdays),calendar="standard")
def <- function(name,units) ncvar_def(name,units,list(xd,yd,td),missval=-9999,prec="float",compression=4)
winter <- last<risk_start
defs <- if (winter) list(def("chill_days","days")) else list(def("cumprob","1"),def("hazard","1"))
path <- file.path(dest,if (hazel) "hazel-onset.nc" else if (winter) "birch-chilling.nc" else "birch-onset.nc")
out <- nc_create(path,defs,force_v4=TRUE)
ncatt_put(out,0,"taxon",if (hazel) "Corylus" else "Betula")
ncatt_put(out,0,"model",if (hazel) "model-corylus-m7-v1" else "model-birch-m7-v1")
ncatt_put(out,0,"region","regional")
ncatt_put(out,0,"validation_domain",if (hazel) "Experimental, geographically unvalidated" else "Sweden only; predictions elsewhere geographically unvalidated")
ncatt_put(out,0,"first_forecast_date",as.character(first))
ncatt_put(out,0,"season_year",year)
ncatt_put(out,0,"day_boundary","UTC daily SILAM summaries; training used Europe/Stockholm")
if (!hazel) ncatt_put(out,0,"wind_conversion","m/s * 3.6 to match Open-Meteo default km/h")
ncatt_put(out,0,"weather_source","Archived first-24-hour SILAM forecasts plus current combined forecast; not observations")
ncatt_put(out,0,"grid_north_pole_latitude",26.7)
ncatt_put(out,0,"grid_north_pole_longitude",-165)
ncatt_put(out,0,"probability_definition","Unconditional probability of onset on or before date, not normalized over available forecast window")
write_field <- function(name,a,i) ncvar_put(out,name,array(a,c(nx,ny,1)),start=c(1,1,i),count=c(nx,ny,1))
# Avoid batch-dependent discretization when evaluating the fitted birch BAM.
predict_eta <- function(d,fit,chunk=50000L) {
  ans <- numeric(nrow(d))
  for (i in seq.int(1L,nrow(d),by=chunk)) {
    idx <- i:min(i+chunk-1L,nrow(d))
    ans[idx] <- as.numeric(predict(fit,newdata=d[idx,,drop=FALSE],type="link",discrete=FALSE))
  }
  if (any(!is.finite(ans))) stop("Nonfinite M7 predictions")
  ans
}
# Compare actual grid cells with direct mgcv predictions.
ix <- unique(round(seq(1,n,length.out=100)))
if (!hazel && winter) {
  # Full-grid numerical smoke test using plausible training covariates.
  # Check chunked predictions against ordinary mgcv prediction and CDF algebra.
  test <- as.data.frame(lapply(fit$model[vars],function(a) rep(as.numeric(quantile(a,.5,na.rm=TRUE)),n)))
  test$doy <- rep(100L,n)
  t0 <- proc.time()[3]
  eta_test <- predict_eta(test,fit)
  stopifnot(max(abs(eta_test[ix]-as.numeric(predict(fit,newdata=test[ix,],type="link",discrete=FALSE))))<1e-8)
  h_test <- -expm1(-exp(eta_test))
  F_test <- -expm1(-5*exp(eta_test))
  stopifnot(all(h_test>=0 & h_test<=1),all(F_test>=h_test & F_test<=1))
  cat("Full-grid M7 numerical test:",n,"cells,",round(proc.time()[3]-t0,2),"seconds\n")
  rm(test,eta_test,h_test,F_test); gc()
}
previous <- numeric(n)
diag <- list()
for (k in seq_along(all_days)) {
  day <- all_days[k]
  if (day>risk_end) break
  idx <- match(day,outdays)
  if (hazel) {
    w <- read_fields(day,TRUE)
    gdd <- gdd+pmax(w$temp_mean,0)
    d <- data.frame(gdd0_jan1=gdd,temp=w$temp_mean,vpd=w$vpd_max)
  } else {
    need_full <- day>=roll_start && day<=risk_end && last>=risk_start
    w <- read_fields(day,need_full)
    if (day<=winter_end) chill <- chill+as.integer(w$temp_mean>=0 & w$temp_mean<=5)
    if (need_full) {
      j <- j%%7L+1L
      pr[,j] <- w$precip_sum
      wi[,j] <- w$wind_mean*3.6
    }
    if (winter && !is.na(idx)) {
      write_field("chill_days",chill,idx)
      cat(as.character(day),"chill range:",range(chill),"\n")
    }
    if (day<risk_start) next
    gdd <- gdd+pmax(w$temp_mean-3.5,0)
    d <- data.frame(doy=rep(as.integer(format(day,"%j")),n),gdd=gdd,chill=chill,
                      temp=w$temp_mean,precip=rowSums(pr),wind=rowMeans(wi),vpd=w$vpd_max)
  }
  beyond <- vapply(vars,function(v) mean(d[[v]]<bounds[1,v] | d[[v]]>bounds[2,v]),numeric(1))
  eta <- predict_eta(d,fit)
  direct <- predict(fit,newdata=d[ix,],type="link",discrete=FALSE)
  stopifnot(max(abs(eta[ix]-direct))<1e-8)
  H <- H+exp(eta)
  F <- -expm1(-H); h <- -expm1(-exp(eta))
  stopifnot(all(is.finite(H)),all(F>=previous & F<=1),all(h>=0 & h<=1))
  previous <- F
  write_field("cumprob",F,idx);write_field("hazard",h,idx)
  diag[[length(diag)+1L]] <- data.frame(date=as.character(day),forecast=day>=first,t(beyond))
  cat(as.character(day),"P(onset) range:",range(F),"\n")
}
nc_close(out);nc_close(forecast)
if(length(diag)) write.csv(do.call(rbind,diag),file.path(dest,"training-range-diagnostics.csv"),row.names=FALSE)
if (hazel) {
  writeLines(paste("Experimental Corylus M7, provisional DOY 1–100:",risk_start,"through",tail(outdays,1)),
             file.path(dest,"summary.txt"))
} else writeLines(c(paste("season",year),paste("archive start",winter_start),paste("forecast dates",first,last),
             paste("model risk starts",risk_start),paste("winter only",winter),
             paste("chilling range",paste(range(chill),collapse="..")),
             "Experimental SILAM-driven predictions; geographic validation Sweden only."),
           file.path(dest,"summary.txt"))
cat(readLines(file.path(dest,"summary.txt")),sep="\n")
