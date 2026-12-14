# Mirror to ACR

每次推送到 `main`，GitHub Actions 都会把 [images.txt](images.txt) 中列出的公开镜像同步到阿里云 ACR。白名单为空时直接成功退出，无需配置凭据。

## 首次配置

在 ACR 创建目标命名空间，确认 GitHub 托管运行器可通过公网访问实例，登录账号有推送权限。如果命名空间关闭了[自动创建仓库](https://help.aliyun.com/zh/acr/user-guide/manage-namespaces)，请先创建对应的目标仓库。

在 GitHub 仓库的 **Settings → Secrets and variables → Actions** 下添加以下仓库级配置。

| 位置 | 名称 | 填写内容 |
| --- | --- | --- |
| [Variables](https://github.com/pengtikui/mirror/settings/variables/actions) | `ACR_REGISTRY` | ACR 控制台显示的公网域名，以 `.aliyuncs.com` 结尾，不含协议和路径 |
| Variables | `ACR_NAMESPACE` | 目标命名空间 |
| [Secrets](https://github.com/pengtikui/mirror/settings/secrets/actions) | `ACR_USERNAME` | ACR 提供的 Docker 登录用户名 |
| Secrets | `ACR_PASSWORD` | ACR 镜像仓库访问密码 |

## 编辑白名单

每行写一个源镜像的完整路径和标签，包含镜像仓库域名。Docker Hub 官方镜像使用 `docker.io/library/` 前缀，其他来源按实际路径填写。可在空格后填写目标仓库名。空行和 `#` 后的内容会被忽略。

```text
docker.io/library/redis:8-alpine
ghcr.io/owner/app:1.0.0 my-app
```

以上示例的目标分别是 `redis:8-alpine` 和 `my-app:1.0.0`，前面统一加上 `<ACR_REGISTRY>/<ACR_NAMESPACE>/`。如果多个源镜像会写入同一仓库的同一标签，请指定不同的目标仓库名。

提交前可在项目根目录用 `python3 mirror.py --dry-run` 预览映射，无需联网或登录。提交到 `main` 后，在 [Actions](https://github.com/pengtikui/mirror/actions/workflows/mirror.yml) 查看日志。仅修改配置或上游标签有更新时，可在该页面选择 **Run workflow → main** 手动同步。

## 同步行为

- 先校验整个白名单。通配符、缺失标签、重复目标等错误会阻止本次同步。
- 使用 [Skopeo](https://github.com/containers/skopeo/blob/main/docs/skopeo-copy.1.md) 匿名拉取源镜像，复制全部平台并保留原标签。目标同名标签可能被更新。
- 如果索引中只有一个运行平台，且其余条目都是 ACR 不支持的 [BuildKit 构建证明](https://docs.docker.com/build/metadata/attestations/attestation-storage/)（配置类型为 `application/vnd.oci.empty.v1+json`），则按该平台的摘要复制镜像，跳过证明。此时目标标签指向平台镜像，摘要与源索引不同。多平台镜像仍完整复制。
- 单个镜像复制失败后继续处理其余镜像，最后列出失败项并标记工作流失败。已成功推送的镜像会保留。
- 从白名单移除条目只会停止后续同步，ACR 中已有的镜像会保留。
