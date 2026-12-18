variable "organization_name" {
  description = "Snowflake organization name: the first part of the account identifier (ORG-ACCOUNT)."
  type        = string
}

variable "account_name" {
  description = "Snowflake account name: the second part of the account identifier (ORG-ACCOUNT)."
  type        = string
}

variable "admin_login_name" {
  description = "Login name of the admin user Terraform signs in as (DESC USER shows it as LOGIN_NAME)."
  type        = string
}

variable "admin_user_name" {
  description = "Name of the admin user (DESC USER shows it as NAME). Receives the credit-cap emails."
  type        = string
}

variable "admin_private_key_path" {
  description = "Private key of the admin user."
  type        = string
  default     = "~/.snowflake/keys/terraform_admin.p8"
}

variable "service_public_key_path" {
  description = "Public key for the service user that dbt, the loader and Airflow sign in as."
  type        = string
  default     = "~/.snowflake/keys/citibike_svc.pub"
}

variable "monthly_credit_quota" {
  description = "Credits the project warehouse may use per month before it is suspended. 1 credit = 1 hour of an X-Small warehouse."
  type        = number
  default     = 10
}

variable "api_public_key_path" {
  description = "Public key for the read-only API service user (v2 Phase 3)."
  type        = string
  default     = "~/.snowflake/keys/citibike_api.pub"
}
