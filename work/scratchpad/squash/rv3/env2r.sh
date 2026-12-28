# source env2r.sh DB ROLE : the plant's two-role environment for DB
export PGPASSWORD=erp
export DATABASE_OWNER_URL=postgres://erp:erp@localhost:5432/$1 DATABASE_URL=postgres://$2:${2}_pw@localhost:5432/$1 ERP_DATABASE_AS_OWNER=1
