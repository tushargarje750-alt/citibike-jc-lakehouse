# v2 Phase 3: read-only access for the metrics API.
#
#   CITIBIKE_API_READER  may use the warehouse and SELECT the gold tables, nothing else
#   CITIBIKE_API_SVC     key-pair service user that has only that role
#
# CITIBIKE_GOLD is created by dbt (as CITIBIKE_TRANSFORMER), so it is referred to by name here.
# The "future" grant makes every table dbt (re)creates in it readable by the API straight away.

locals {
  api_public_key = join("", [
    for line in split("\n", trimspace(file(pathexpand(var.api_public_key_path)))) :
    trimspace(line) if !startswith(trimspace(line), "-----")
  ])

  gold_schema = "\"${snowflake_database.citibike.name}\".\"CITIBIKE_GOLD\""
}

resource "snowflake_account_role" "api_reader" {
  name    = "CITIBIKE_API_READER"
  comment = "Read-only: SELECT on the CITIBIKE_GOLD tables. Used by the metrics API. Managed by Terraform."
}

resource "snowflake_grant_account_role" "api_reader_to_sysadmin" {
  role_name        = snowflake_account_role.api_reader.fully_qualified_name
  parent_role_name = "SYSADMIN"
}

resource "snowflake_grant_privileges_to_account_role" "api_warehouse" {
  account_role_name = snowflake_account_role.api_reader.fully_qualified_name
  privileges        = ["USAGE"]

  on_account_object {
    object_type = "WAREHOUSE"
    object_name = snowflake_warehouse.citibike.fully_qualified_name
  }
}

resource "snowflake_grant_privileges_to_account_role" "api_database" {
  account_role_name = snowflake_account_role.api_reader.fully_qualified_name
  privileges        = ["USAGE"]

  on_account_object {
    object_type = "DATABASE"
    object_name = snowflake_database.citibike.fully_qualified_name
  }
}

resource "snowflake_grant_privileges_to_account_role" "api_gold_schema" {
  account_role_name = snowflake_account_role.api_reader.fully_qualified_name
  privileges        = ["USAGE"]

  on_schema {
    schema_name = local.gold_schema
  }
}

# The gold tables that exist today ...
resource "snowflake_grant_privileges_to_account_role" "api_gold_tables" {
  account_role_name = snowflake_account_role.api_reader.fully_qualified_name
  privileges        = ["SELECT"]

  on_schema_object {
    all {
      object_type_plural = "TABLES"
      in_schema          = local.gold_schema
    }
  }
}

# ... and every gold table dbt creates or replaces later.
resource "snowflake_grant_privileges_to_account_role" "api_gold_future_tables" {
  account_role_name = snowflake_account_role.api_reader.fully_qualified_name
  privileges        = ["SELECT"]

  on_schema_object {
    future {
      object_type_plural = "TABLES"
      in_schema          = local.gold_schema
    }
  }
}

resource "snowflake_service_user" "api" {
  name              = "CITIBIKE_API_SVC"
  display_name      = "Citi Bike API (read-only)"
  comment           = "Key-pair sign-in only. Read-only metrics API. Managed by Terraform."
  rsa_public_key    = local.api_public_key
  default_role      = snowflake_account_role.api_reader.name
  default_warehouse = snowflake_warehouse.citibike.name
  default_namespace = "${snowflake_database.citibike.name}.CITIBIKE_GOLD"
}

resource "snowflake_grant_account_role" "api_reader_to_api_user" {
  role_name = snowflake_account_role.api_reader.fully_qualified_name
  user_name = snowflake_service_user.api.fully_qualified_name
}
