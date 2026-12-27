refresh_datasets <- function() {
  if (!exists("path", envir = .GlobalEnv) || !is.list(path)) {
    stop("Run from the repository root with .Rprofile enabled")
  }

  sdtm_sources <- list.files("original-sdtmdata", pattern = "\\.xpt$", full.names = TRUE)
  sdtm_sources <- sdtm_sources[basename(sdtm_sources) != "ts.xpt"]
  if (length(sdtm_sources) == 0L) {
    stop("No SDTM XPT files found in original-sdtmdata/")
  }

  original_path <- path
  work_dir <- tempfile("pilot5-refresh-")
  if (!dir.create(work_dir)) stop("Could not create ", work_dir)
  old_options <- options()
  on.exit({
    path <<- original_path
    options(pilot5.sdtm_output_dir = old_options$pilot5.sdtm_output_dir)
    unlink(work_dir, recursive = TRUE)
  })
  path$sdtm <<- file.path(work_dir, "sdtm")
  path$adam_json <<- file.path(work_dir, "adam")
  path$output <<- file.path(work_dir, "tlfs")
  for (dir in c(path$sdtm, path$adam_json, path$output)) {
    if (!dir.create(dir, recursive = TRUE)) stop("Could not create ", dir)
  }
  options(pilot5.sdtm_output_dir = path$sdtm)

  sdtm_names <- paste0(tolower(tools::file_path_sans_ext(basename(sdtm_sources))), ".json")
  sdtm_outputs <- file.path(path$sdtm, sdtm_names)
  programs <- c(
    "adsl.r", "adae.r", "adlbc.r", "adtte.r", "adadas.r",
    "tlf-demographic.r", "tlf-efficacy.r", "tlf-kmplot.r", "tlf-primary.r"
  )
  adam_names <- paste0(c("adsl", "adae", "adlbc", "adtte", "adadas"), ".json")
  tlf_names <- c(
    "out/tlf-demographic-pilot5.out",
    "rtf/tlf-efficacy-pilot5.rtf",
    "pdf/tlf-kmplot-pilot5.pdf",
    "rtf/tlf-primary-pilot5.rtf"
  )
  outputs <- c(file.path(path$adam_json, adam_names), file.path(path$output, tlf_names))

  source(file.path(path$programs, "convert_xpt_to_datasetjson.r"), local = FALSE)
  missing_sdtm <- sdtm_outputs[!file.exists(sdtm_outputs) | file.info(sdtm_outputs)$size == 0L]
  if (length(missing_sdtm) > 0L) {
    stop("Missing or empty SDTM outputs: ", paste(missing_sdtm, collapse = ", "))
  }

  source(file.path(path$programs, "pilot5-helper-fcns.r"), local = FALSE)
  for (i in seq_along(programs)) {
    message("Running ", programs[[i]])
    source(file.path(path$programs, programs[[i]]), local = FALSE)
    if (!file.exists(outputs[[i]]) || file.info(outputs[[i]])$size == 0L) {
      stop("Missing or empty output from ", programs[[i]], ": ", outputs[[i]])
    }
  }

  destinations <- c(
    file.path(original_path$sdtm, sdtm_names),
    file.path(original_path$adam_json, adam_names),
    file.path(original_path$output, tlf_names)
  )
  if (!all(file.copy(c(sdtm_outputs, outputs), destinations, overwrite = TRUE))) {
    stop("Could not copy all refreshed outputs into the submission folders")
  }
}

refresh_datasets()
