# Crea la máquina de P02 en AWS. Pegar ENTERO en AWS CloudShell (el icono >_ de la barra de arriba).
# Crea: la clave SSH «p02», un grupo de seguridad con los puertos 22 y 80, una máquina Ubuntu 24.04
# (2 vCPU, 4 GB, 30 GB de disco) que instala Docker sola al arrancar, y una IP fija (Elastic IP).
# Se puede volver a pegar sin miedo: lo que ya existe no lo duplica (salvo la máquina: mirad antes en EC2).

CLAVE_PUBLICA='ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIEhmxwvEBG/JxQ5vg5e9BPPWzWZyVhsJdAalCZOth4SO manu'

echo "== Región: $AWS_REGION"

# 1. Nuestra clave pública (para entrar por SSH)
echo "$CLAVE_PUBLICA" > /tmp/p02.pub
aws ec2 import-key-pair --key-name p02 --public-key-material fileb:///tmp/p02.pub >/dev/null 2>&1 \
  && echo "== Clave p02 importada" || echo "== La clave p02 ya estaba"

# 2. Grupo de seguridad: 22 (SSH) y 80 (nginx) abiertos. SSH solo admite clave, nunca contraseña.
VPC=$(aws ec2 describe-vpcs --filters Name=is-default,Values=true --query 'Vpcs[0].VpcId' --output text)
SG=$(aws ec2 describe-security-groups --filters Name=group-name,Values=p02-sg --query 'SecurityGroups[0].GroupId' --output text)
if [ "$SG" = "None" ]; then
  SG=$(aws ec2 create-security-group --group-name p02-sg --description "P02 notificaciones: SSH y HTTP" \
       --vpc-id "$VPC" --query GroupId --output text)
  aws ec2 authorize-security-group-ingress --group-id "$SG" --protocol tcp --port 22 --cidr 0.0.0.0/0 >/dev/null
  aws ec2 authorize-security-group-ingress --group-id "$SG" --protocol tcp --port 80 --cidr 0.0.0.0/0 >/dev/null
fi
echo "== Grupo de seguridad: $SG (puertos 22 y 80)"

# 3. Ubuntu 24.04 oficial (x86) y un script que instala Docker al primer arranque
AMI=$(aws ssm get-parameters --names /aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id \
      --query 'Parameters[0].Value' --output text)
cat > /tmp/inicio.sh <<'FIN'
#!/bin/bash
curl -fsSL https://get.docker.com | sh
usermod -aG docker ubuntu
FIN

# 4. La máquina: t3.medium; si la cuenta (plan gratuito) no la deja, c7i-flex.large. Las dos: 2 vCPU y 4 GB.
for TIPO in t3.medium c7i-flex.large; do
  ID=$(aws ec2 run-instances --image-id "$AMI" --instance-type "$TIPO" --key-name p02 --security-group-ids "$SG" \
       --block-device-mappings 'DeviceName=/dev/sda1,Ebs={VolumeSize=30,VolumeType=gp3}' \
       --user-data file:///tmp/inicio.sh \
       --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=p02-notificaciones}]' \
       --query 'Instances[0].InstanceId' --output text 2>/tmp/error) && break
  echo "== $TIPO no disponible: $(tail -1 /tmp/error)"
  ID=""
done
if [ -z "$ID" ]; then
  echo "== NO SE HA PODIDO CREAR LA MÁQUINA: revisa los errores de arriba (cuota, tipo de máquina o región)"
else
echo "== Máquina $ID ($TIPO) creada; esperando a que arranque..."
aws ec2 wait instance-running --instance-ids "$ID"

# 5. IP fija (Elastic IP): no cambia aunque la máquina se pare y vuelva a arrancar
ALLOC=$(aws ec2 allocate-address --domain vpc --query AllocationId --output text)
aws ec2 associate-address --instance-id "$ID" --allocation-id "$ALLOC" >/dev/null
IP=$(aws ec2 describe-addresses --allocation-ids "$ALLOC" --query 'Addresses[0].PublicIp' --output text)

echo
echo "=============================================="
echo "  LISTO. Máquina: $ID ($TIPO)"
echo "  IP FIJA: $IP"
echo "  Espera 2-3 minutos (instala Docker) y entra con:"
echo "  ssh -i \$env:USERPROFILE\\.ssh\\id_ed25519 ubuntu@$IP"
echo "=============================================="
fi
