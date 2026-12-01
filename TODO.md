# 删繁就简

1️⃣不需要'> '行和HTIL审批块以及question提问块的提示符重绘了，整个提示符重绘机制放弃，如果可以的话删除ui_redraw.py，原因在于2️⃣，但要保留prompt_toolkit依赖（命令补全还是需要的）形式如下：

> 你好

------
Thinking...
...
------
Answer...
...
------
[ctx: \*%] [tokens: \*] [time: \*]

#注意，当此刻一轮对话结束时，下面再弹出'> '

> [下一轮对话...]

2️⃣关于cron和background机制：  
统一口径，设置HTIL.lock锁，当开始HITL块审批或进行question提问时，上锁，如果此时cron或background到达，则阻塞（若一直未进行审批，持久性cron可能会在被阻塞期间触发多次，只保留最近一次触发的cron即可），当用户审批完成后再将cron和background插入消息中，并在终端打印绿色的[background done]和[cron trigger]（这也是为什么我敢放弃HITL审批块和question提问块重绘的原因，因为没有任何打印到终端上的东西可以冲散这些过程了）,cron和background任务的实效性应当由用户自己保证（这么想：你都开approvals模式了，还想着无人值守吗？这是用户的问题），还有cron和background均支持主Agent空闲时唤醒，正好表现为：'> [cron trigger] ...'以及'> [background done] ...'