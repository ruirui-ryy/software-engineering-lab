# UML与实现对应

01-07为实验二原始设计基线的副本，包含类图、组件图、两种状态图及三张时序图。保留其“待确认”注释，便于追溯。

08为实验三实际实现补充图：数据库表与类图实体对应；用户为单角色，凭证字段内嵌报名；应用服务集中实现业务事务；SQLite BEGIN IMMEDIATE替代建议中的逐对象行锁；活动查询使用只读快照。实现选择与规则假设详见源码说明及计划，不修改原实验二成果。

PNG与同名PUML为交付文件。渲染08使用Java与PlantUML 1.2026.0（工具不打包）：

```powershell
java -jar plantuml-1.2026.0.jar -charset UTF-8 -tpng 08-implementation.puml
```
