output "account_identifier" {
  description = "Value for SNOWFLAKE_ACCOUNT in .env."
  value       = "${var.organization_name}-${var.account_name}"
}

output "warehouse" {
  value = snowflake_warehouse.citibike.name
}

output "database" {
  value = snowflake_database.citibike.name
}

output "schemas" {
  value = [for s in snowflake_schema.this : s.name]
}

output "role" {
  value = snowflake_account_role.transformer.name
}

output "service_user" {
  value = snowflake_service_user.citibike.name
}

output "monthly_credit_quota" {
  value = snowflake_resource_monitor.citibike.credit_quota
}

output "api_role" {
  value = snowflake_account_role.api_reader.name
}

output "api_user" {
  value = snowflake_service_user.api.name
}
