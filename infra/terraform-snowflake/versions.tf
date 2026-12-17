terraform {
  required_version = ">= 1.6.0"

  required_providers {
    snowflake = {
      source  = "snowflakedb/snowflake"
      version = ">= 2.24.0, < 3.0.0"
    }
  }
}

# Terraform signs in as your own Snowflake user with a key pair (no password).
# The values come from terraform.tfvars, which is git-ignored.
provider "snowflake" {
  organization_name = var.organization_name
  account_name      = var.account_name
  user              = var.admin_login_name
  role              = "ACCOUNTADMIN"
  authenticator     = "SNOWFLAKE_JWT"
  private_key       = file(pathexpand(var.admin_private_key_path))
}
