# Minority Report

[^jUjU software](../../README.md) · [Project directory](../README.md) · **Interactive demo**

In the fictional case of Governor Vale, a confession could cost him more time in prison. How much should that change the way we read his later actions?

I built a simulated court that applies nine different sets of rules to the same record. The judges weigh the original harm, responsibility, repair and later choices. The middle score gives the court’s result. The dissent explains what a single number leaves out.

## Try the case

1. [Open the hearing](https://yandleyick.com/minority-report/?via=github-software) and switch between **With confession** and **Without confession**. Watch which votes move.
2. [Inspect the evidence](https://yandleyick.com/minority-report/?via=github-software#example/evidence) to see which claims count and which lack support.
3. [Read both opinions](https://yandleyick.com/minority-report/?via=github-software#example/opinions) and compare the reasons behind the votes.

The court can withhold a score when the record is too thin. Its rules describe how the simulation weighs the available evidence. They can’t predict anyone’s future behavior.

The browser editor and my private plugin share the same TypeScript rules. I keep the source with the court project and use fictional records for the public example.

[Meet the nine judges](https://yandleyick.com/minority-report/?via=github-software#judges) · [Plugin Creation](../plugin-creation/README.md)
