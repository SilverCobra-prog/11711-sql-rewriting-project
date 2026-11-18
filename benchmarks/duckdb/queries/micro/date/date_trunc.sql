SELECT sum(epoch_ms(date_trunc('minute', ts)))::HUGEINT FROM timestamps
