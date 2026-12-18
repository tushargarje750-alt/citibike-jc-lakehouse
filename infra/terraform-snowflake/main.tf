# Snowflake side of Citi Bike v2. Separate from infra/terraform (Databricks):
# its own folder, its own state, nothing shared.
#
#   CITIBIKE_MONITOR   credit cap: emails at 50% and 80%, suspends the warehouse at 100%
#   CITIBIKE_WH        X-Small warehouse, suspends after 60 s idle
#   CITIBIKE           database
#     CITIBIKE_LANDING   stage and load manifest (created here)
#     CITIBIKE_BRONZE    raw trips and weather (created here)
#     CITIBIKE_SILVER,
#     CITIBIKE_GOLD      created by dbt on its first run
#   CITIBIKE_TRANSFORMER  loads and transforms (loader, dbt, Airflow)
#   CITIBIKE_SVC          service user (key pair only) with that role
#   CITIBIKE_API_READER,
#   CITIBIKE_API_SVC      read-only role and user for the metrics API (api_reader.tf)

locals {
  # The public key file has header and footer lines; Snowflake wants only the key body on one line.
  service_public_key = join("", [
    for line in split("\n", trimspace(file(pathexpand(var.service_public_key_path)))) :
    trimspace(line) if !startswith(trimspace(line), "-----")
  ])

  schemas = {
    landing = "CITIBIKE_LANDING"
    bronze  = "CITIBIKE_BRONZE"
  }
}

# ---------------------------------------------------------------- cost guard

resource "snowflake_resource_monitor" "citibike" {
  name         = "CITIBIKE_MONITOR"
  credit_quota = var.monthly_credit_quota

  # Without a start time and frequency, Snowflake starts counting now and resets monthly.
  notify_triggers           = [50, 80]
  suspend_trigger           = 100
  suspend_immediate_trigger = 110
  notify_users              = [var.admin_user_name]
}

resource "snowflake_warehouse" "citibike" {
  name                         = "CITIBIKE_WH"
  warehouse_size               = "XSMALL"
  auto_suspend                 = 60
  auto_resume                  = "true"
  initially_suspended          = true
  statement_timeout_in_seconds = 1800 # no single query may run longer than 30 minutes
  resource_monitor             = snowflake_resource_monitor.citibike.name
  comment                      = "Citi Bike v2: loader, dbt, Airflow and API. Managed by Terraform."
}

# ---------------------------------------------------------------- storage

resource "snowflake_database" "citibike" {
  name    = "CITIBIKE"
  comment = "Citi Bike Jersey City & Hoboken lakehouse, Snowflake copy. Managed by Terraform."
}

resource "snowflake_schema" "this" {
  for_each = local.schemas

  database = snowflake_database.citibike.name
  name     = each.value
  comment  = "Managed by Terraform."
}

# ---------------------------------------------------------------- access

resource "snowflake_account_role" "transformer" {
  name    = "CITIBIKE_TRANSFORMER"
  comment = "Loads, transforms and reads the CITIBIKE database."
}

# Admin roles inherit the project role, so you can see everything it creates in Snowsight.
resource "snowflake_grant_account_role" "transformer_to_sysadmin" {
  role_name        = snowflake_account_role.transformer.fully_qualified_name
  parent_role_name = "SYSADMIN"
}

resource "snowflake_grant_privileges_to_account_role" "warehouse" {
  account_role_name = snowflake_account_role.transformer.fully_qualified_name
  privileges        = ["USAGE", "OPERATE", "MONITOR"]

  on_account_object {
    object_type = "WAREHOUSE"
    object_name = snowflake_warehouse.citibike.fully_qualified_name
  }
}

# CREATE SCHEMA lets dbt create the silver, gold and ci_ schemas itself.
resource "snowflake_grant_privileges_to_account_role" "database" {
  account_role_name = snowflake_account_role.transformer.fully_qualified_name
  privileges        = ["USAGE", "CREATE SCHEMA"]

  on_account_object {
    object_type = "DATABASE"
    object_name = snowflake_database.citibike.fully_qualified_name
  }
}

resource "snowflake_grant_privileges_to_account_role" "schemas" {
  for_each = snowflake_schema.this

  account_role_name = snowflake_account_role.transformer.fully_qualified_name
  privileges        = ["USAGE", "CREATE TABLE", "CREATE VIEW", "CREATE STAGE", "CREATE FILE FORMAT"]

  on_schema {
    schema_name = each.value.fully_qualified_name
  }
}

resource "snowflake_service_user" "citibike" {
  name              = "CITIBIKE_SVC"
  display_name      = "Citi Bike service user"
  comment           = "Key-pair sign-in only. Used by the loader, dbt and Airflow. Managed by Terraform."
  rsa_public_key    = local.service_public_key
  default_role      = snowflake_account_role.transformer.name
  default_warehouse = snowflake_warehouse.citibike.name
  default_namespace = snowflake_database.citibike.name
}

resource "snowflake_grant_account_role" "transformer_to_service_user" {
  role_name = snowflake_account_role.transformer.fully_qualified_name
  user_name = snowflake_service_user.citibike.fully_qualified_name
}
